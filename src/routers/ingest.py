"""账表上传与多格式万能导入路由。"""

from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from src.cleaner import clean_rows, load_and_clean_file, split_clean_and_reversals
from src.deps import get_db_path, run_audit_rules_pipeline
from src.rules import pair_and_net_reversals
from src.schemas import (
    AlertItem,
    DirtyRecordItem,
    IngestTemplateItem,
    IngestTemplatesResponse,
    ReversalPairItem,
    SkippedProcedureItem,
    TableReconciliationInfo,
    UnmatchedReversalItem,
    UploadAuditResponse,
)
from src.storage import (
    find_import_template_by_signature,
    get_batch_alerts,
    init_db,
    list_import_templates,
    save_audit_run,
    save_batch_metadata,
    save_import_template,
)
from src.universal_ingest import (
    compute_header_signature,
    detect_header_row,
    extract_mapped_rows_and_summaries,
    infer_column_mapping,
    read_tabular_sheets,
)

router = APIRouter()


@router.post(
    "/api/v1/audit/upload",
    response_model=UploadAuditResponse,
    tags=["审计排查"],
)
async def upload_and_audit_csv(
    file: UploadFile = File(...),
    split_window_days: int = 1,
    materiality_threshold: Decimal = Decimal("0"),
    enable_timing_rules: bool = False,
    enable_keyword_rules: bool = False,
    enable_fuzzy_vendor: bool = False,
    duplicate_date_tolerance: int = 0,
    outlier_method: str = "iqr",
    min_group_size: int = 4,
    allow_reversals: bool = False,
    split_threshold: Decimal = Decimal("5000"),
    exempt_travel_weekend: bool = False,
    enable_near_threshold: bool = False,
    near_threshold_min_count: int = 2,
    db_path: Path = Depends(get_db_path),
) -> UploadAuditResponse:
    """上传报销流水 CSV/Excel，执行清洗、审计规则排查并原子落库。"""
    if split_window_days < 1 or split_window_days > 30:
        raise HTTPException(
            status_code=400,
            detail="split_window_days 必须在 1 到 30 之间",
        )
    if split_threshold <= 0:
        raise HTTPException(
            status_code=400,
            detail="split_threshold 必须大于 0",
        )
    if materiality_threshold < 0:
        raise HTTPException(
            status_code=400,
            detail="materiality_threshold 不能小于 0",
        )
    if duplicate_date_tolerance < 0 or duplicate_date_tolerance > 15:
        raise HTTPException(
            status_code=400,
            detail="duplicate_date_tolerance 必须在 0 到 15 之间",
        )
    if outlier_method not in ("iqr", "log_iqr"):
        raise HTTPException(
            status_code=400,
            detail="outlier_method 仅支持 'iqr' 或 'log_iqr'",
        )
    if min_group_size < 4:
        raise HTTPException(
            status_code=400,
            detail="min_group_size 不能小于 4",
        )

    filename = file.filename or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise HTTPException(status_code=400, detail="仅支持上传 .csv 或 .xlsx 格式的文件")

    raw_bytes = await file.read()
    if not raw_bytes or not raw_bytes.strip():
        raise HTTPException(status_code=400, detail="上传的文件内容为空")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp_file:
            tmp_file.write(raw_bytes)
            tmp_path = Path(tmp_file.name)

        try:
            clean_records, dirty_records = load_and_clean_file(
                tmp_path,
                allow_reversals=allow_reversals,
            )
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400,
                detail="CSV 文件编码无法识别，请保存为 UTF-8 编码后重试",
            ) from exc
        except Exception as exc:
            if suffix == ".xlsx":
                raise HTTPException(
                    status_code=400,
                    detail="Excel (.xlsx) 文件无法读取或已损坏，请确认格式有效后重试",
                ) from exc
            raise
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)

    if allow_reversals:
        positive_records, reversal_records = split_clean_and_reversals(clean_records)
        active_records, paired_reversals, unmatched_reversals = pair_and_net_reversals(
            positive_records,
            reversal_records,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
        )
        stored_clean_records = positive_records
    else:
        active_records = clean_records
        paired_reversals = []
        unmatched_reversals = []
        stored_clean_records = clean_records

    init_db(db_path)
    storage_alerts, whitelist_exempt_count = run_audit_rules_pipeline(
        db_path,
        active_records,
        split_window_days=split_window_days,
        split_threshold=split_threshold,
        materiality_threshold=materiality_threshold,
        enable_timing_rules=enable_timing_rules,
        enable_keyword_rules=enable_keyword_rules,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        duplicate_date_tolerance=duplicate_date_tolerance,
        outlier_method=outlier_method,
        min_group_size=min_group_size,
        exempt_travel_weekend=exempt_travel_weekend,
        enable_near_threshold=enable_near_threshold,
        near_threshold_min_count=near_threshold_min_count,
    )

    batch_id = save_audit_run(
        db_path=db_path,
        source_file=filename,
        clean_records=stored_clean_records,
        dirty_records=dirty_records,
        alerts=storage_alerts,
    )
    save_batch_metadata(
        db_path,
        batch_id,
        dirty_records=[
            {
                "row_number": item["row_number"],
                "voucher_id": item["voucher_id"],
                "reasons": item["reasons"],
            }
            for item in dirty_records
        ],
        reversal_pairs=[
            {
                "original_voucher_id": p["original_voucher_id"],
                "original_row_number": p["original_row_number"],
                "original_date": p["original_date"],
                "reversal_voucher_id": p["reversal_voucher_id"],
                "reversal_row_number": p["reversal_row_number"],
                "reversal_date": p["reversal_date"],
                "department": p["department"],
                "vendor": p["vendor"],
                "amount": f"{p['amount']:.2f}",
            }
            for p in paired_reversals
        ],
        unmatched_reversals=[
            {
                "voucher_id": u["voucher_id"],
                "row_number": u["row_number"],
                "expense_date": u["expense_date"],
                "department": u["department"],
                "vendor": u["vendor"],
                "amount": f"{u['amount']:.2f}",
                "note": u["note"],
            }
            for u in unmatched_reversals
        ],
        audit_params={
            "split_window_days": split_window_days,
            "materiality_threshold": str(materiality_threshold),
            "enable_timing_rules": enable_timing_rules,
            "enable_keyword_rules": enable_keyword_rules,
            "enable_fuzzy_vendor": enable_fuzzy_vendor,
            "duplicate_date_tolerance": duplicate_date_tolerance,
            "outlier_method": outlier_method,
            "min_group_size": min_group_size,
            "allow_reversals": allow_reversals,
            "split_threshold": str(split_threshold),
            "exempt_travel_weekend": exempt_travel_weekend,
            "enable_near_threshold": enable_near_threshold,
            "near_threshold_min_count": near_threshold_min_count,
            "whitelist_exempt_count": whitelist_exempt_count,
            "has_vendor": True,
            "has_date": True,
            "has_note": True,
        },
    )
    saved_alerts = get_batch_alerts(db_path, batch_id)

    return UploadAuditResponse(
        batch_id=batch_id,
        source_file=filename,
        total_rows=len(stored_clean_records) + len(paired_reversals) + len(unmatched_reversals) + len(dirty_records),
        clean_rows=len(stored_clean_records),
        dirty_rows=len(dirty_records),
        alert_count=len(saved_alerts),
        dirty_records=[
            DirtyRecordItem(
                row_number=item["row_number"],
                voucher_id=item["voucher_id"],
                reasons=item["reasons"],
            )
            for item in dirty_records
        ],
        alerts=[AlertItem(**alert) for alert in saved_alerts],
        reversal_pairs=[
            ReversalPairItem(
                original_voucher_id=p["original_voucher_id"],
                original_row_number=p["original_row_number"],
                original_date=p["original_date"],
                reversal_voucher_id=p["reversal_voucher_id"],
                reversal_row_number=p["reversal_row_number"],
                reversal_date=p["reversal_date"],
                department=p["department"],
                vendor=p["vendor"],
                amount=f"{p['amount']:.2f}",
            )
            for p in paired_reversals
        ],
        unmatched_reversals=[
            UnmatchedReversalItem(
                voucher_id=u["voucher_id"],
                row_number=u["row_number"],
                expense_date=u["expense_date"],
                department=u["department"],
                vendor=u["vendor"],
                amount=f"{u['amount']:.2f}",
                note=u["note"],
            )
            for u in unmatched_reversals
        ],
        whitelist_exempt_count=whitelist_exempt_count,
    )


@router.post(
    "/api/v1/ingest/inspect",
    tags=["万能导入"],
)
async def ingest_inspect(
    file: UploadFile = File(...),
    file_kind: str = "expense",
    sheet_name: str | None = None,
    header_row_index: int | None = None,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    """探测多格式账表结构：返回 Sheet 列表、表头行、前 10 行预览、字段映射建议及合计行试算。"""
    if file_kind not in ("expense", "bank"):
        raise HTTPException(status_code=400, detail="file_kind 仅支持 'expense' 或 'bank'")

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传的文件内容为空")

    filename = file.filename or "upload"
    try:
        parsed = read_tabular_sheets(raw_bytes, filename=filename)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无法读取文件：{exc}") from exc

    sheets = parsed["sheets"]
    chosen_name = sheet_name if (sheet_name and any(s["name"] == sheet_name for s in sheets)) else parsed["recommended_sheet"]
    chosen_sheet = next(s for s in sheets if s["name"] == chosen_name)
    rows = chosen_sheet["rows"]
    if not rows:
        raise HTTPException(status_code=400, detail="所选工作表为空")

    rec_header_idx = (
        int(header_row_index)
        if (header_row_index is not None and 0 <= int(header_row_index) < len(rows))
        else detect_header_row(rows, file_kind=file_kind)
    )
    headers = [str(h or "").strip() for h in rows[rec_header_idx]]
    data_sample = rows[rec_header_idx + 1 : rec_header_idx + 11]

    init_db(db_path)
    sig = compute_header_signature(headers)
    matched_tpl = find_import_template_by_signature(db_path, file_kind=file_kind, header_signature=sig)

    mapping_suggestions = infer_column_mapping(
        headers=headers,
        sample_rows=data_sample,
        file_kind=file_kind,
        saved_template=matched_tpl,
    )
    flat_mapping = {k: v["source_col"] for k, v in mapping_suggestions.items() if v["source_col"]}

    table_recon: dict[str, Any] = {
        "source_total": "",
        "parsed_total": "0.00",
        "diff_amount": "",
        "summary_row_count": 0,
    }
    summary_rows: list[dict[str, Any]] = []
    skipped_procs: list[dict[str, str]] = []
    active_procs: list[str] = []
    if flat_mapping.get("amount") or flat_mapping.get("debit_amount") or flat_mapping.get("credit_amount"):
        extracted = extract_mapped_rows_and_summaries(
            rows=rows,
            header_row_index=rec_header_idx,
            column_mapping=flat_mapping,
            file_kind=file_kind,
        )
        table_recon = extracted["table_reconciliation"]
        summary_rows = extracted["summary_rows"]
        active_procs = extracted["active_procedures"]
        skipped_procs = extracted["skipped_procedures"]

    return {
        "filename": filename,
        "file_kind": file_kind,
        "detected_format": parsed["detected_format"],
        "sheets": [
            {
                "name": s["name"],
                "row_count": len(s["rows"]),
                "has_merged_cells": bool(s["has_merged_cells"]),
                "recommended": s["name"] == parsed["recommended_sheet"],
            }
            for s in sheets
        ],
        "selected_sheet": chosen_name,
        "header_row_index": rec_header_idx,
        "header_signature": sig,
        "headers": headers,
        "preview_rows": data_sample,
        "mapping_suggestions": mapping_suggestions,
        "matched_template": matched_tpl,
        "summary_rows": summary_rows,
        "table_reconciliation": table_recon,
        "active_procedures": active_procs,
        "skipped_procedures": skipped_procs,
    }


@router.post(
    "/api/v1/ingest/commit",
    response_model=UploadAuditResponse,
    tags=["万能导入"],
)
async def ingest_commit(
    file: UploadFile = File(...),
    sheet_name: str = Form(""),
    header_row_index: int = Form(0),
    column_mapping_json: str = Form("{}"),
    save_template_name: str = Form(""),
    split_window_days: int = Form(3),
    split_threshold: Decimal = Form(Decimal("5000")),
    materiality_threshold: Decimal = Form(Decimal("500")),
    enable_timing_rules: bool = Form(True),
    exempt_travel_weekend: bool = Form(True),
    enable_keyword_rules: bool = Form(True),
    allow_reversals: bool = Form(True),
    enable_fuzzy_vendor: bool = Form(True),
    duplicate_date_tolerance: int = Form(1),
    outlier_method: str = Form("log_iqr"),
    min_group_size: int = Form(10),
    enable_near_threshold: bool = Form(True),
    near_threshold_min_count: int = Form(2),
    db_path: Path = Depends(get_db_path),
) -> UploadAuditResponse:
    """按确认的 Sheet、表头行与字段映射执行万能导入、降级审计与模板保存。"""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传的文件内容为空")

    filename = file.filename or "upload"
    try:
        column_mapping = json.loads(column_mapping_json or "{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="字段映射 JSON 格式无效") from exc
    if not isinstance(column_mapping, dict):
        raise HTTPException(status_code=400, detail="字段映射必须是对象")

    try:
        parsed = read_tabular_sheets(raw_bytes, filename=filename)
        sheets = parsed["sheets"]
        chosen_name = sheet_name if (sheet_name and any(s["name"] == sheet_name for s in sheets)) else parsed["recommended_sheet"]
        chosen_sheet = next(s for s in sheets if s["name"] == chosen_name)
        extracted = extract_mapped_rows_and_summaries(
            rows=chosen_sheet["rows"],
            header_row_index=int(header_row_index),
            column_mapping={str(k): str(v) for k, v in column_mapping.items() if v},
            file_kind="expense",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析失败：{exc}") from exc

    init_db(db_path)
    if save_template_name.strip():
        sig = compute_header_signature(extracted["headers"])
        save_import_template(
            db_path=db_path,
            template_name=save_template_name.strip(),
            file_kind="expense",
            header_signature=sig,
            mapping={str(k): str(v) for k, v in column_mapping.items() if v},
            header_row_index=int(header_row_index),
        )

    clean_records, dirty_records = clean_rows(
        extracted["raw_records"],
        allow_reversals=allow_reversals,
    )

    if allow_reversals:
        positive_records, reversal_records = split_clean_and_reversals(clean_records)
        active_records, paired_reversals, unmatched_reversals = pair_and_net_reversals(
            positive_records,
            reversal_records,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
        )
        stored_clean_records = positive_records
    else:
        active_records = clean_records
        paired_reversals = []
        unmatched_reversals = []
        stored_clean_records = clean_records

    has_vendor = bool(column_mapping.get("vendor"))
    has_date = bool(column_mapping.get("expense_date"))
    has_note = bool(column_mapping.get("note"))

    storage_alerts, whitelist_exempt_count = run_audit_rules_pipeline(
        db_path,
        active_records,
        split_window_days=split_window_days,
        split_threshold=split_threshold,
        materiality_threshold=materiality_threshold,
        enable_timing_rules=enable_timing_rules,
        enable_keyword_rules=enable_keyword_rules,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        duplicate_date_tolerance=duplicate_date_tolerance,
        outlier_method=outlier_method,
        min_group_size=min_group_size,
        exempt_travel_weekend=exempt_travel_weekend,
        enable_near_threshold=enable_near_threshold,
        near_threshold_min_count=near_threshold_min_count,
        has_vendor=has_vendor,
        has_date=has_date,
        has_note=has_note,
    )
    batch_id = save_audit_run(
        db_path=db_path,
        source_file=filename,
        clean_records=stored_clean_records,
        dirty_records=dirty_records,
        alerts=storage_alerts,
    )
    save_batch_metadata(
        db_path,
        batch_id,
        dirty_records=[
            {
                "row_number": item["row_number"],
                "voucher_id": item["voucher_id"],
                "reasons": item["reasons"],
            }
            for item in dirty_records
        ],
        reversal_pairs=[
            {
                "original_voucher_id": p["original_voucher_id"],
                "original_row_number": p["original_row_number"],
                "original_date": p["original_date"],
                "reversal_voucher_id": p["reversal_voucher_id"],
                "reversal_row_number": p["reversal_row_number"],
                "reversal_date": p["reversal_date"],
                "department": p["department"],
                "vendor": p["vendor"],
                "amount": f"{p['amount']:.2f}",
            }
            for p in paired_reversals
        ],
        unmatched_reversals=[
            {
                "voucher_id": u["voucher_id"],
                "row_number": u["row_number"],
                "expense_date": u["expense_date"],
                "department": u["department"],
                "vendor": u["vendor"],
                "amount": f"{u['amount']:.2f}",
                "note": u["note"],
            }
            for u in unmatched_reversals
        ],
        skipped_procedures=list(extracted["skipped_procedures"]),
        audit_params={
            "split_window_days": split_window_days,
            "materiality_threshold": str(materiality_threshold),
            "enable_timing_rules": enable_timing_rules,
            "enable_keyword_rules": enable_keyword_rules,
            "enable_fuzzy_vendor": enable_fuzzy_vendor,
            "duplicate_date_tolerance": duplicate_date_tolerance,
            "outlier_method": outlier_method,
            "min_group_size": min_group_size,
            "allow_reversals": allow_reversals,
            "split_threshold": str(split_threshold),
            "exempt_travel_weekend": exempt_travel_weekend,
            "enable_near_threshold": enable_near_threshold,
            "near_threshold_min_count": near_threshold_min_count,
            "whitelist_exempt_count": whitelist_exempt_count,
            "has_vendor": has_vendor,
            "has_date": has_date,
            "has_note": has_note,
        },
    )
    saved_alerts = get_batch_alerts(db_path, batch_id)

    return UploadAuditResponse(
        batch_id=batch_id,
        source_file=filename,
        total_rows=len(stored_clean_records) + len(paired_reversals) + len(unmatched_reversals) + len(dirty_records),
        clean_rows=len(stored_clean_records),
        dirty_rows=len(dirty_records),
        alert_count=len(saved_alerts),
        dirty_records=[
            DirtyRecordItem(
                row_number=item["row_number"],
                voucher_id=item["voucher_id"],
                reasons=item["reasons"],
            )
            for item in dirty_records
        ],
        alerts=[AlertItem(**alert) for alert in saved_alerts],
        reversal_pairs=[
            ReversalPairItem(
                original_voucher_id=p["original_voucher_id"],
                original_row_number=p["original_row_number"],
                original_date=p["original_date"],
                reversal_voucher_id=p["reversal_voucher_id"],
                reversal_row_number=p["reversal_row_number"],
                reversal_date=p["reversal_date"],
                department=p["department"],
                vendor=p["vendor"],
                amount=f"{p['amount']:.2f}",
            )
            for p in paired_reversals
        ],
        unmatched_reversals=[
            UnmatchedReversalItem(
                voucher_id=u["voucher_id"],
                row_number=u["row_number"],
                expense_date=u["expense_date"],
                department=u["department"],
                vendor=u["vendor"],
                amount=f"{u['amount']:.2f}",
                note=u["note"],
            )
            for u in unmatched_reversals
        ],
        active_procedures=extracted["active_procedures"],
        skipped_procedures=[
            SkippedProcedureItem(**sp) for sp in extracted["skipped_procedures"]
        ],
        table_reconciliation=TableReconciliationInfo(**extracted["table_reconciliation"]),
        whitelist_exempt_count=whitelist_exempt_count,
    )


@router.get(
    "/api/v1/ingest/templates",
    response_model=IngestTemplatesResponse,
    tags=["万能导入"],
)
def read_ingest_templates(
    file_kind: str | None = None,
    db_path: Path = Depends(get_db_path),
) -> IngestTemplatesResponse:
    """查询已保存的表头导入映射模板列表。"""
    init_db(db_path)
    rows = list_import_templates(db_path, file_kind=file_kind)
    return IngestTemplatesResponse(templates=[IngestTemplateItem(**r) for r in rows])
