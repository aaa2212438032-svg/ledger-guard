"""银企对账核销路由（含 VAT 价税合计、手续费容差、N 对 1 合并付款与 1 对 N 分批付款）。"""

from __future__ import annotations

import tempfile
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from src.deps import format_reconciliation_response, get_db_path
from src.reconciler import (
    _clean_bank_raw_rows,
    parse_bank_statements_file,
    reconcile_ledger_and_bank,
)
from src.schemas import ReconciliationResponse
from src.storage import (
    batch_exists,
    get_bank_reconciliation,
    get_batch_expenses,
    init_db,
    save_bank_reconciliation,
    yuan_to_cents,
)
from src.universal_ingest import (
    detect_header_row,
    extract_mapped_rows_and_summaries,
    infer_column_mapping,
    read_tabular_sheets,
)

router = APIRouter(tags=["银企对账"])


@router.post(
    "/api/v1/batches/{batch_id}/reconcile",
    response_model=ReconciliationResponse,
)
async def reconcile_batch_with_bank(
    batch_id: int,
    file: UploadFile = File(...),
    date_tolerance_days: int = 3,
    enable_consolidated_matching: bool = False,
    fee_tolerance_yuan: Decimal = Decimal("0"),
    max_bundle_size: int = 5,
    enable_fuzzy_counterparty: bool = False,
    enable_tax_rate_matching: bool = False,
    enable_split_payment_matching: bool = False,
    db_path: Path = Depends(get_db_path),
) -> ReconciliationResponse:
    """上传银行对账单，与指定批次账面流水执行银企多层核销并落库。"""
    if date_tolerance_days < 0 or date_tolerance_days > 15:
        raise HTTPException(
            status_code=400,
            detail="date_tolerance_days 必须在 0 到 15 之间",
        )
    if fee_tolerance_yuan < 0 or fee_tolerance_yuan > Decimal("50"):
        raise HTTPException(
            status_code=400,
            detail="fee_tolerance_yuan 必须在 0 到 50 之间",
        )
    if max_bundle_size < 2 or max_bundle_size > 8:
        raise HTTPException(
            status_code=400,
            detail="max_bundle_size 必须在 2 到 8 之间",
        )

    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in (".csv", ".tsv", ".xlsx", ".xls"):
        raise HTTPException(
            status_code=400,
            detail="仅支持上传 .csv、.tsv、.xlsx 或 .xls 格式的银行对账单",
        )

    raw_bytes = await file.read()
    if not raw_bytes or not raw_bytes.strip():
        raise HTTPException(status_code=400, detail="上传的银行对账单内容为空")

    if suffix in (".tsv", ".xls"):
        try:
            parsed = read_tabular_sheets(raw_bytes, filename=filename)
            chosen_sheet = next(
                s for s in parsed["sheets"] if s["name"] == parsed["recommended_sheet"]
            )
            rows = chosen_sheet["rows"]
            h_idx = detect_header_row(rows, file_kind="bank")
            headers = [str(h or "").strip() for h in rows[h_idx]]
            sample = rows[h_idx + 1 : h_idx + 11]
            suggestions = infer_column_mapping(headers, sample, file_kind="bank")
            flat_map = {k: v["source_col"] for k, v in suggestions.items() if v["source_col"]}
            extracted = extract_mapped_rows_and_summaries(
                rows=rows,
                header_row_index=h_idx,
                column_mapping=flat_map,
                file_kind="bank",
            )
            clean_bank_txs, dirty_bank_txs = _clean_bank_raw_rows(extracted["raw_records"])
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"银行对账单（{suffix}）文件无法读取或已损坏，请确认格式有效后重试",
            ) from exc
    else:
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
                tmp_file.write(raw_bytes)
                tmp_path = Path(tmp_file.name)

            try:
                clean_bank_txs, dirty_bank_txs = parse_bank_statements_file(tmp_path)
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="银行对账单编码无法识别，请保存为 UTF-8 编码后重试",
                ) from exc
            except Exception as exc:
                if suffix == ".xlsx":
                    raise HTTPException(
                        status_code=400,
                        detail="银行对账单 Excel (.xlsx) 文件无法读取或已损坏，请确认格式有效后重试",
                    ) from exc
                raise
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    expenses = get_batch_expenses(db_path, batch_id)
    try:
        recon_result = reconcile_ledger_and_bank(
            expenses=expenses,
            bank_txs=clean_bank_txs,
            date_tolerance_days=date_tolerance_days,
            fee_tolerance_cents=yuan_to_cents(fee_tolerance_yuan),
            enable_consolidated_matching=enable_consolidated_matching,
            max_bundle_size=max_bundle_size,
            enable_fuzzy_counterparty=enable_fuzzy_counterparty,
            enable_tax_rate_matching=enable_tax_rate_matching,
            enable_split_payment_matching=enable_split_payment_matching,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"银企对账校验失败：{exc}") from exc

    save_bank_reconciliation(
        db_path=db_path,
        batch_id=batch_id,
        clean_bank_txs=clean_bank_txs,
        reconciliation_items=recon_result["items"],
    )
    saved = get_bank_reconciliation(db_path, batch_id)
    if saved is None:
        return format_reconciliation_response(
            {"batch_id": batch_id, "summary": recon_result["summary"], "items": []},
            dirty_bank_rows=len(dirty_bank_txs),
        )
    return format_reconciliation_response(saved, dirty_bank_rows=len(dirty_bank_txs))


@router.get(
    "/api/v1/batches/{batch_id}/reconciliation",
    response_model=ReconciliationResponse,
)
def read_batch_reconciliation(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> ReconciliationResponse:
    """查询指定批次已落库的银企对账汇总与明细（经原生 SQL LEFT JOIN 关联）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    saved = get_bank_reconciliation(db_path, batch_id)
    if saved is None:
        raise HTTPException(
            status_code=404,
            detail=f"批次 batch_id={batch_id} 尚未执行银企对账",
        )
    return format_reconciliation_response(saved)
