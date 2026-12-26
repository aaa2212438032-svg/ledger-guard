"""LedgerGuard v0.3 FastAPI 后端 REST API 路由层。

设计原则：
- 保持路由层薄而清晰，清洗、审计规则与 SQLite 持久化全部复用 v0.1/v0.2 已有模块。
- 数据库路径通过 `get_db_path()` 依赖注入，便于 pytest 使用 `tmp_path` 隔离测试。
"""

from __future__ import annotations

import tempfile
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import Body, Depends, FastAPI, File, HTTPException, Response, UploadFile

from src.cleaner import load_and_clean_csv, load_and_clean_file, split_clean_and_reversals
from src.llm_client import (
    LLMClient,
    LLMConfigError,
    LLMServiceError,
    OpenAICompatibleLLMClient,
)
from src.reconciler import parse_bank_statements_csv, parse_bank_statements_file, reconcile_ledger_and_bank
from src.report_docx import build_audit_report_docx_bytes
from src.reporter import generate_batch_report
from src.rules import (
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_keyword_red_flags,
    detect_split_approvals,
    detect_timing_anomalies,
    pair_and_net_reversals,
)
from src.schemas import (
    AlertItem,
    AlertReviewRequest,
    AlertReviewResponse,
    BatchAlertsResponse,
    BatchExpensesResponse,
    BatchListItem,
    BatchListResponse,
    BatchReportResponse,
    BatchSummaryResponse,
    DepartmentSummaryItem,
    DirtyRecordItem,
    EvidenceRef,
    ExpenseRecordItem,
    HealthResponse,
    ReconciliationItem,
    ReconciliationResponse,
    ReconciliationSummary,
    ReportVerification,
    ReversalPairItem,
    StructuredAuditReport,
    UnmatchedReversalItem,
    UploadAuditResponse,
)
from src.storage import (
    batch_exists,
    get_alert_by_id,
    get_bank_reconciliation,
    get_batch,
    get_batch_alerts,
    get_batch_expenses,
    get_department_summary,
    init_db,
    list_batches,
    save_audit_run,
    save_bank_reconciliation,
    update_alert_review,
    yuan_to_cents,
)
from src.workpaper import build_audit_workpaper_bytes

APP_VERSION = "0.3.0"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "ledger_guard.db"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """服务启动时幂等初始化默认 SQLite 数据库表结构。"""
    init_db(DEFAULT_DB_PATH)
    yield


app = FastAPI(
    title="LedgerGuard API",
    version=APP_VERSION,
    description="企业费用流水异常排查与审计留痕后端接口（v0.3）。",
    lifespan=lifespan,
)


def get_db_path() -> Path:
    """获取当前请求的 SQLite 数据库路径（测试时可通过 dependency_overrides 覆盖）。"""
    return DEFAULT_DB_PATH


def get_llm_client() -> LLMClient:
    """获取大模型客户端实例（测试时可通过 dependency_overrides 注入 FakeLLMClient）。"""
    return OpenAICompatibleLLMClient()


def _adapt_alerts_for_storage(
    duplicate_alerts: list[dict[str, Any]],
    split_alerts: list[dict[str, Any]],
    outlier_alerts: list[dict[str, Any]],
    timing_alerts: list[dict[str, Any]] | None = None,
    keyword_alerts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """将规则函数输出的结构化告警适配为 storage.save_audit_run 所需格式。"""
    storage_alerts: list[dict[str, Any]] = []

    for alert in duplicate_alerts:
        fp = alert["fingerprint"]
        vouchers = "、".join(alert["voucher_ids"])
        storage_alerts.append(
            {
                "rule_name": "duplicate_claims",
                "summary": (
                    f"{fp['expense_date']} {fp['vendor']} 金额 {fp['amount']:.2f} "
                    f"重复 {alert['count']} 次（{vouchers}）"
                ),
                "details": alert,
            }
        )

    for alert in split_alerts:
        grp = alert["group"]
        vouchers = "、".join(alert["voucher_ids"])
        window_days = grp.get("window_days", 1)
        rule_name = "split_approvals_window" if window_days > 1 else "split_approvals"
        storage_alerts.append(
            {
                "rule_name": rule_name,
                "summary": (
                    f"{grp['expense_date']} {grp['department']} {grp['vendor']} "
                    f"{alert['count']} 笔合计 {alert['total_amount']:.2f} >= {alert['threshold']:.2f}（{vouchers}）"
                ),
                "details": alert,
            }
        )

    for alert in outlier_alerts:
        storage_alerts.append(
            {
                "rule_name": "amount_outliers",
                "summary": (
                    f"{alert['voucher_id']} {alert['category']} 金额 {alert['amount']:.2f} "
                    f"> 上边缘 {alert['upper_bound']:.2f}"
                ),
                "details": alert,
            }
        )

    for alert in timing_alerts or []:
        reason_text = "、".join(alert["reasons"])
        storage_alerts.append(
            {
                "rule_name": "timing_anomalies",
                "summary": (
                    f"{alert['expense_date']} {alert['department']} {alert['voucher_id']} "
                    f"金额 {alert['amount']:.2f}（{reason_text}）"
                ),
                "details": alert,
            }
        )

    for alert in keyword_alerts or []:
        kw_text = "、".join(alert["matched_keywords"])
        storage_alerts.append(
            {
                "rule_name": "keyword_red_flags",
                "summary": (
                    f"{alert['voucher_id']} {alert['department']} 金额 {alert['amount']:.2f} "
                    f"摘要命中敏感词【{kw_text}】（{alert['note']}）"
                ),
                "details": alert,
            }
        )

    return storage_alerts


@app.get("/health", response_model=HealthResponse, tags=["系统"])
def health_check() -> HealthResponse:
    """健康检查：返回服务状态与版本号。"""
    return HealthResponse(status="ok", version=APP_VERSION)


@app.post(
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
    db_path: Path = Depends(get_db_path),
) -> UploadAuditResponse:
    """上传报销流水 CSV/Excel，执行清洗、审计规则排查并原子落库（默认参数 100% 向后兼容）。"""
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

    # 红字冲销识别与 1 对 1 自动对冲（仅在 allow_reversals=True 时分离负数记录）
    if allow_reversals:
        positive_records, reversal_records = split_clean_and_reversals(clean_records)
        active_records, paired_reversals, unmatched_reversals = pair_and_net_reversals(
            positive_records,
            reversal_records,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
        )
        # expenses 表与银企对账继续保留纯正数记录以维持试算平衡
        stored_clean_records = positive_records
    else:
        active_records = clean_records
        paired_reversals = []
        unmatched_reversals = []
        stored_clean_records = clean_records

    duplicate_alerts = detect_duplicate_claims(
        active_records,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        date_tolerance_days=duplicate_date_tolerance,
    )
    split_alerts = detect_split_approvals(
        active_records,
        threshold=split_threshold,
        window_days=split_window_days,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        min_single_ratio=Decimal("0.30") if enable_fuzzy_vendor else Decimal("0"),
        exclude_exact_duplicates=enable_fuzzy_vendor,
    )
    outlier_alerts = detect_amount_outliers(
        active_records,
        iqr_multiplier=Decimal("2.5") if outlier_method == "log_iqr" else Decimal("1.5"),
        min_group_size=min_group_size,
        materiality_threshold=materiality_threshold,
        method=outlier_method,
    )
    timing_alerts = (
        detect_timing_anomalies(
            active_records,
            materiality_threshold=materiality_threshold,
            exempt_travel_weekend=exempt_travel_weekend,
        )
        if enable_timing_rules
        else []
    )
    keyword_alerts = (
        detect_keyword_red_flags(active_records)
        if enable_keyword_rules
        else []
    )
    storage_alerts = _adapt_alerts_for_storage(
        duplicate_alerts,
        split_alerts,
        outlier_alerts,
        timing_alerts=timing_alerts,
        keyword_alerts=keyword_alerts,
    )

    init_db(db_path)
    batch_id = save_audit_run(
        db_path=db_path,
        source_file=filename,
        clean_records=stored_clean_records,
        dirty_records=dirty_records,
        alerts=storage_alerts,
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
    )


@app.get(
    "/api/v1/batches/{batch_id}/alerts",
    response_model=BatchAlertsResponse,
    tags=["批次查询"],
)
def read_batch_alerts(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchAlertsResponse:
    """按 batch_id 查询该批次全部落库告警。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    alerts = get_batch_alerts(db_path, batch_id)
    return BatchAlertsResponse(
        batch_id=batch_id,
        alert_count=len(alerts),
        alerts=[AlertItem(**alert) for alert in alerts],
    )


@app.get(
    "/api/v1/batches/{batch_id}/summary",
    response_model=BatchSummaryResponse,
    tags=["批次查询"],
)
def read_batch_summary(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchSummaryResponse:
    """按 batch_id 查询该批次各部门费用 SQL 聚合汇总。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    rows = get_department_summary(db_path, batch_id)
    return BatchSummaryResponse(
        batch_id=batch_id,
        departments=[
            DepartmentSummaryItem(
                department=row["department"],
                expense_count=row["expense_count"],
                total_amount_cents=row["total_amount_cents"],
                total_amount=f"{row['total_amount']:.2f}",
            )
            for row in rows
        ],
    )


@app.get(
    "/api/v1/batches/{batch_id}/expenses",
    response_model=BatchExpensesResponse,
    tags=["批次查询"],
)
def read_batch_expenses(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchExpensesResponse:
    """按 batch_id 查询该批次全部合法入库的原始流水明细。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    rows = get_batch_expenses(db_path, batch_id)
    return BatchExpensesResponse(
        batch_id=batch_id,
        expense_count=len(rows),
        expenses=[
            ExpenseRecordItem(
                row_number=row["row_number"],
                voucher_id=row["voucher_id"],
                expense_date=row["expense_date"],
                department=row["department"],
                category=row["category"],
                vendor=row["vendor"],
                amount_cents=row["amount_cents"],
                amount=f"{row['amount']:.2f}",
                note=row["note"],
            )
            for row in rows
        ],
    )


@app.post(
    "/api/v1/batches/{batch_id}/report",
    response_model=BatchReportResponse,
    tags=["风险简报"],
)
def create_batch_report(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
    llm_client: LLMClient = Depends(get_llm_client),
) -> BatchReportResponse:
    """为指定批次生成可溯源中文 Markdown 风险简报（先查库 404，再调模型）。"""
    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    summary = get_department_summary(db_path, batch_id)
    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    reconciliation = get_bank_reconciliation(db_path, batch_id)

    try:
        report_data = generate_batch_report(
            batch_info=batch_info,
            summary=summary,
            alerts=alerts,
            llm_client=llm_client,
            expenses=expenses,
            reconciliation=reconciliation,
        )
    except LLMConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return BatchReportResponse(
        batch_id=report_data["batch_id"],
        source_file=report_data["source_file"],
        model=report_data["model"],
        alert_count=report_data["alert_count"],
        report_markdown=report_data["report_markdown"],
        evidence_refs=[EvidenceRef(**ref) for ref in report_data["evidence_refs"]],
        generated_at=report_data["generated_at"],
        verification=(
            ReportVerification(**report_data["verification"])
            if report_data.get("verification") is not None
            else None
        ),
        structured_report=(
            StructuredAuditReport(**report_data["structured_report"])
            if report_data.get("structured_report") is not None
            else None
        ),
    )


def _format_reconciliation_response(
    data: dict[str, Any],
    dirty_bank_rows: int = 0,
) -> ReconciliationResponse:
    summary = data["summary"]
    return ReconciliationResponse(
        batch_id=data["batch_id"],
        summary=ReconciliationSummary(
            book_total=f"{summary['book_total']:.2f}",
            bank_total=f"{summary['bank_total']:.2f}",
            net_diff=f"{summary['net_diff']:.2f}",
            matched_count=summary["matched_count"],
            matched_amount=f"{summary['matched_amount']:.2f}",
            mismatch_count=summary["mismatch_count"],
            book_only_count=summary["book_only_count"],
            book_only_amount=f"{summary['book_only_amount']:.2f}",
            bank_only_count=summary["bank_only_count"],
            bank_only_amount=f"{summary['bank_only_amount']:.2f}",
            match_rate=float(summary["match_rate"]),
            is_balanced=bool(summary["is_balanced"]),
            dirty_bank_rows=dirty_bank_rows,
            consolidated_group_count=int(summary.get("consolidated_group_count", 0)),
            fee_adjusted_count=int(summary.get("fee_adjusted_count", 0)),
        ),
        items=[
            ReconciliationItem(
                id=item["id"],
                match_status=item["match_status"],
                voucher_id=item["voucher_id"],
                expense_date=item["expense_date"],
                department=item["department"],
                vendor=item["vendor"],
                bank_tx_id=item["bank_tx_id"],
                tx_date=item["tx_date"],
                counterparty=item["counterparty"],
                ref_voucher_id=item["ref_voucher_id"],
                book_amount=f"{item['book_amount']:.2f}",
                bank_amount=f"{item['bank_amount']:.2f}",
                diff_amount=f"{item['diff_amount']:.2f}",
                match_note=item["match_note"],
            )
            for item in data["items"]
        ],
    )


@app.post(
    "/api/v1/batches/{batch_id}/reconcile",
    response_model=ReconciliationResponse,
    tags=["银企对账"],
)
async def reconcile_batch_with_bank(
    batch_id: int,
    file: UploadFile = File(...),
    date_tolerance_days: int = 3,
    enable_consolidated_matching: bool = False,
    fee_tolerance_yuan: Decimal = Decimal("0"),
    max_bundle_size: int = 5,
    enable_fuzzy_counterparty: bool = False,
    db_path: Path = Depends(get_db_path),
) -> ReconciliationResponse:
    """上传银行对账单 CSV，与指定批次账面流水执行银企对账并落库（默认参数 100% 兼容 v2.2）。"""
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
    if suffix not in (".csv", ".xlsx"):
        raise HTTPException(status_code=400, detail="仅支持上传 .csv 或 .xlsx 格式的银行对账单")

    raw_bytes = await file.read()
    if not raw_bytes or not raw_bytes.strip():
        raise HTTPException(status_code=400, detail="上传的银行对账单内容为空")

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
    recon_result = reconcile_ledger_and_bank(
        expenses=expenses,
        bank_txs=clean_bank_txs,
        date_tolerance_days=date_tolerance_days,
        fee_tolerance_cents=yuan_to_cents(fee_tolerance_yuan),
        enable_consolidated_matching=enable_consolidated_matching,
        max_bundle_size=max_bundle_size,
        enable_fuzzy_counterparty=enable_fuzzy_counterparty,
    )
    save_bank_reconciliation(
        db_path=db_path,
        batch_id=batch_id,
        clean_bank_txs=clean_bank_txs,
        reconciliation_items=recon_result["items"],
    )
    saved = get_bank_reconciliation(db_path, batch_id)
    if saved is None:
        return _format_reconciliation_response(
            {"batch_id": batch_id, "summary": recon_result["summary"], "items": []},
            dirty_bank_rows=len(dirty_bank_txs),
        )
    return _format_reconciliation_response(saved, dirty_bank_rows=len(dirty_bank_txs))


@app.get(
    "/api/v1/batches/{batch_id}/reconciliation",
    response_model=ReconciliationResponse,
    tags=["银企对账"],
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
    return _format_reconciliation_response(saved)


@app.patch(
    "/api/v1/alerts/{alert_id}/review",
    response_model=AlertReviewResponse,
    tags=["告警复核"],
)
def review_alert(
    alert_id: int,
    payload: AlertReviewRequest,
    db_path: Path = Depends(get_db_path),
) -> AlertReviewResponse:
    """更新单条审计告警的人工复核状态、复核人与核查说明并留痕时间戳。"""
    init_db(db_path)
    existing = get_alert_by_id(db_path, alert_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")

    try:
        updated = update_alert_review(
            db_path=db_path,
            alert_id=alert_id,
            review_status=payload.review_status,
            reviewer=payload.reviewer,
            review_comment=payload.review_comment,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if updated is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")
    return AlertReviewResponse(**updated)


@app.get(
    "/api/v1/batches/{batch_id}/workpaper",
    tags=["审计底稿"],
)
def download_batch_workpaper(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> Response:
    """导出指定批次的 4 页签标准 Excel 审计底稿（.xlsx）。"""
    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    departments = get_department_summary(db_path, batch_id)
    alerts = get_batch_alerts(db_path, batch_id)
    reconciliation = get_bank_reconciliation(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)

    xlsx_bytes = build_audit_workpaper_bytes(
        batch_info=batch_info,
        departments=departments,
        alerts=alerts,
        reconciliation=reconciliation,
        expenses=expenses,
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="ledger_guard_batch_{batch_id}_workpaper.xlsx"'
        },
    )


@app.get(
    "/api/v1/batches",
    response_model=BatchListResponse,
    tags=["批次查询"],
)
def read_batches(
    limit: int = 50,
    db_path: Path = Depends(get_db_path),
) -> BatchListResponse:
    """按 id 降序返回近期历史审计批次列表（含告警数与已复核数）。"""
    init_db(db_path)
    rows = list_batches(db_path, limit=limit)
    return BatchListResponse(batches=[BatchListItem(**r) for r in rows])


@app.post(
    "/api/v1/reports/export-docx",
    tags=["审计报告"],
)
def export_report_docx(
    report_payload: dict[str, Any] = Body(...),
) -> Response:
    """无状态导出正式 Word（.docx）专项内部审计报告，不重复调用大模型。"""
    docx_bytes = build_audit_report_docx_bytes(report_payload)
    batch_id = int(report_payload.get("batch_id") or 0)
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="ledger_guard_report_batch_{batch_id}.docx"'
        },
    )
