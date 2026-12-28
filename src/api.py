"""LedgerGuard v0.3 FastAPI 后端 REST API 路由层。

设计原则：
- 保持路由层薄而清晰，清洗、审计规则与 SQLite 持久化全部复用 v0.1/v0.2 已有模块。
- 数据库路径通过 `get_db_path()` 依赖注入，便于 pytest 使用 `tmp_path` 隔离测试。
"""

from __future__ import annotations

import json
import tempfile
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.cleaner import clean_rows, load_and_clean_csv, load_and_clean_file, split_clean_and_reversals
from src.exporter import (
    build_all_departments_inquiry_zip,
    build_department_inquiry_xlsx,
    get_inquiry_departments,
)
from src.llm_client import (
    LLMClient,
    LLMConfigError,
    LLMServiceError,
    OpenAICompatibleLLMClient,
    build_local_llm_client,
    get_report_capabilities,
)
from src.reconciler import (
    _clean_bank_raw_rows,
    parse_bank_statements_csv,
    parse_bank_statements_file,
    reconcile_ledger_and_bank,
)
from src.report_docx import build_audit_report_docx_bytes
from src.reporter import generate_batch_report
from src.rules import (
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_keyword_red_flags,
    detect_near_threshold_approvals,
    detect_split_approvals,
    detect_timing_anomalies,
    filter_whitelisted_records,
    pair_and_net_reversals,
)
from src.schemas import (
    AlertItem,
    AlertReviewLogsResponse,
    AlertReviewRequest,
    AlertReviewResponse,
    BatchAlertsResponse,
    BatchArchiveRequest,
    BatchArchiveResponse,
    BatchAuditLogItem,
    BatchAuditLogsResponse,
    BatchExpensesResponse,
    BatchListItem,
    BatchListResponse,
    BatchMetadataResponse,
    BatchReportResponse,
    BatchSummaryResponse,
    CategoryThresholdItem,
    CategoryThresholdsResponse,
    CategoryThresholdUpsertRequest,
    CustomKeywordCreateRequest,
    CustomKeywordItem,
    CustomKeywordsResponse,
    DeleteBatchResponse,
    DepartmentSummaryItem,
    DirtyRecordItem,
    EvidenceRef,
    ExpenseRecordItem,
    HealthResponse,
    IngestTemplateItem,
    IngestTemplatesResponse,
    InquiryDepartmentItem,
    InquiryDepartmentsResponse,
    ReauditBatchRequest,
    ReauditBatchResponse,
    ReconciliationItem,
    ReconciliationResponse,
    ReconciliationSummary,
    ReportCapabilitiesResponse,
    ReportModeOption,
    ReportVerification,
    ReversalPairItem,
    ReviewLogItem,
    SkippedProcedureItem,
    StructuredAuditReport,
    TableReconciliationInfo,
    UnmatchedReversalItem,
    UploadAuditResponse,
    VendorHistorySummary,
    VendorWhitelistCreateRequest,
    VendorWhitelistItem,
    VendorWhitelistResponse,
)
from src.storage import (
    add_custom_keyword,
    add_vendor_whitelist,
    archive_batch,
    batch_exists,
    delete_batch,
    delete_category_threshold,
    delete_custom_keyword,
    delete_vendor_whitelist,
    find_import_template_by_signature,
    get_alert_by_id,
    get_alert_review_logs,
    get_bank_reconciliation,
    get_batch,
    get_batch_alerts,
    get_batch_expenses,
    get_batch_metadata,
    get_batch_report,
    get_category_threshold_map,
    get_department_summary,
    get_vendor_history,
    get_vendor_history_batch,
    get_whitelisted_normalized_set,
    init_db,
    list_batch_audit_logs,
    list_batches,
    list_category_thresholds,
    list_custom_keywords,
    list_import_templates,
    list_vendor_whitelist,
    replace_batch_alerts,
    restore_batch,
    save_audit_run,
    save_bank_reconciliation,
    save_batch_metadata,
    save_batch_report,
    save_import_template,
    update_alert_review,
    upsert_category_threshold,
    yuan_to_cents,
)
from src.universal_ingest import (
    compute_header_signature,
    detect_header_row,
    extract_mapped_rows_and_summaries,
    infer_column_mapping,
    read_tabular_sheets,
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

# 允许本地现代 Web 前端（Vite dev server）跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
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
    near_threshold_alerts: list[dict[str, Any]] | None = None,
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

    for alert in near_threshold_alerts or []:
        vouchers = "、".join(alert["voucher_ids"])
        vendor_part = f" {alert['vendor']}" if alert.get("vendor") else ""
        storage_alerts.append(
            {
                "rule_name": "near_threshold",
                "summary": (
                    f"{alert['department']}{vendor_part} 累计 {alert['count']} 笔落入审批线 "
                    f"{alert['threshold']:.2f} 下方 {alert['ratio_band']} 卡线区间"
                    f"（{alert['lower_bound']:.2f}–{alert['threshold']:.2f}，{alert['risk_level']}，{vouchers}）"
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
        custom_hit = alert.get("matched_custom_keywords") or []
        custom_note = f"（含自定义敏感词：{'、'.join(custom_hit)}）" if custom_hit else ""
        storage_alerts.append(
            {
                "rule_name": "keyword_red_flags",
                "summary": (
                    f"{alert['voucher_id']} {alert['department']} 金额 {alert['amount']:.2f} "
                    f"摘要命中敏感词【{kw_text}】{custom_note}（{alert['note']}）"
                ),
                "details": alert,
            }
        )

    return storage_alerts


def _extract_primary_vendor(details: dict[str, Any]) -> str:
    if details.get("vendor"):
        return str(details["vendor"]).strip()
    fp = details.get("fingerprint")
    if isinstance(fp, dict) and fp.get("vendor"):
        return str(fp["vendor"]).strip()
    grp = details.get("group")
    if isinstance(grp, dict) and grp.get("vendor"):
        return str(grp["vendor"]).strip()
    if isinstance(details.get("vendors_involved"), list) and details["vendors_involved"]:
        return str(details["vendors_involved"][0]).strip()
    return ""


def _enrich_alerts_with_vendor_history(
    db_path: Path,
    batch_id: int,
    alerts: list[dict[str, Any]],
) -> list[AlertItem]:
    vendors = [
        v for v in (_extract_primary_vendor(al.get("details") or {}) for al in alerts) if v
    ]
    history_map = get_vendor_history_batch(db_path, vendors, exclude_batch_id=batch_id)
    enriched: list[AlertItem] = []
    for al in alerts:
        vendor_name = _extract_primary_vendor(al.get("details") or {})
        vh = (
            VendorHistorySummary(**history_map[vendor_name.lower()])
            if vendor_name and vendor_name.lower() in history_map
            else None
        )
        enriched.append(AlertItem(**al, vendor_history=vh))
    return enriched


def _run_audit_rules_pipeline(
    db_path: Path,
    records: list[dict[str, Any]],
    *,
    split_window_days: int,
    split_threshold: Decimal,
    materiality_threshold: Decimal,
    enable_timing_rules: bool,
    enable_keyword_rules: bool,
    enable_fuzzy_vendor: bool,
    duplicate_date_tolerance: int,
    outlier_method: str,
    min_group_size: int,
    exempt_travel_weekend: bool,
    enable_near_threshold: bool,
    near_threshold_min_count: int = 2,
    has_vendor: bool = True,
    has_date: bool = True,
    has_note: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """统一审计规则执行管线：单源读取分科目审批线/白名单/自定义敏感词并产出落库告警与豁免计数。"""
    cat_thresholds = get_category_threshold_map(db_path)
    whitelist_set = get_whitelisted_normalized_set(db_path)
    custom_kws = list_custom_keywords(db_path)
    rule_records, whitelist_exempt_count = filter_whitelisted_records(records, whitelist_set)

    duplicate_alerts = (
        detect_duplicate_claims(
            rule_records,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
            date_tolerance_days=duplicate_date_tolerance,
        )
        if (has_vendor and has_date)
        else []
    )
    split_alerts = (
        detect_split_approvals(
            rule_records,
            threshold=split_threshold,
            window_days=split_window_days,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
            min_single_ratio=Decimal("0.30") if enable_fuzzy_vendor else Decimal("0"),
            exclude_exact_duplicates=enable_fuzzy_vendor,
            category_thresholds=cat_thresholds,
        )
        if (has_vendor and has_date)
        else []
    )
    near_threshold_alerts = (
        detect_near_threshold_approvals(
            rule_records,
            default_threshold=split_threshold,
            category_thresholds=cat_thresholds,
            min_count=near_threshold_min_count,
            enable_fuzzy_vendor=enable_fuzzy_vendor,
        )
        if enable_near_threshold
        else []
    )
    eff_outlier_method = outlier_method if outlier_method in ("iqr", "log_iqr") else "log_iqr"
    outlier_alerts = detect_amount_outliers(
        rule_records,
        iqr_multiplier=Decimal("2.5") if eff_outlier_method == "log_iqr" else Decimal("1.5"),
        min_group_size=max(4, min_group_size),
        materiality_threshold=materiality_threshold,
        method=eff_outlier_method,
    )
    timing_alerts = (
        detect_timing_anomalies(
            rule_records,
            materiality_threshold=materiality_threshold,
            exempt_travel_weekend=exempt_travel_weekend,
        )
        if (enable_timing_rules and has_date)
        else []
    )
    keyword_alerts = (
        detect_keyword_red_flags(rule_records, custom_keywords=custom_kws)
        if (enable_keyword_rules and has_note)
        else []
    )
    storage_alerts = _adapt_alerts_for_storage(
        duplicate_alerts,
        split_alerts,
        outlier_alerts,
        timing_alerts=timing_alerts,
        keyword_alerts=keyword_alerts,
        near_threshold_alerts=near_threshold_alerts,
    )
    return storage_alerts, whitelist_exempt_count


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
    enable_near_threshold: bool = False,
    near_threshold_min_count: int = 2,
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

    init_db(db_path)
    storage_alerts, whitelist_exempt_count = _run_audit_rules_pipeline(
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


@app.get(
    "/api/v1/batches/{batch_id}/alerts",
    response_model=BatchAlertsResponse,
    tags=["批次查询"],
)
def read_batch_alerts(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchAlertsResponse:
    """按 batch_id 查询该批次全部落库告警（附带往来单位历史确认为发现计数）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    alerts = get_batch_alerts(db_path, batch_id)
    return BatchAlertsResponse(
        batch_id=batch_id,
        alert_count=len(alerts),
        alerts=_enrich_alerts_with_vendor_history(db_path, batch_id, alerts),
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
    meta = get_batch_metadata(db_path, batch_id)
    exempt_cnt = int((meta.get("audit_params") or {}).get("whitelist_exempt_count", 0))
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
        whitelist_exempt_count=exempt_cnt,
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


@app.get(
    "/api/v1/reports/capabilities",
    response_model=ReportCapabilitiesResponse,
    tags=["风险简报"],
)
def read_report_capabilities() -> ReportCapabilitiesResponse:
    """查询当前后端支持的审计报告生成模式与可用状态（绝不返回 API Key）。"""
    caps = get_report_capabilities()
    return ReportCapabilitiesResponse(
        default_mode=str(caps["default_mode"]),
        offline_available=bool(caps["offline_available"]),
        cloud_masked_available=bool(caps["cloud_masked_available"]),
        local_llm_available=bool(caps["local_llm_available"]),
        modes=[ReportModeOption(**m) for m in caps["modes"]],
    )


@app.post(
    "/api/v1/batches/{batch_id}/report",
    response_model=BatchReportResponse,
    tags=["风险简报"],
)
def create_batch_report(
    batch_id: int,
    report_mode: str = "auto",
    db_path: Path = Depends(get_db_path),
    llm_client: LLMClient = Depends(get_llm_client),
) -> BatchReportResponse:
    """为指定批次生成内部审计报告（支持 auto / offline / cloud_masked / local_llm 模式及外发三层脱敏）。"""
    if report_mode not in ("auto", "offline", "cloud_masked", "local_llm"):
        raise HTTPException(
            status_code=400,
            detail="report_mode 仅支持 'auto'、'offline'、'cloud_masked' 或 'local_llm'",
        )

    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    summary = get_department_summary(db_path, batch_id)
    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    reconciliation = get_bank_reconciliation(db_path, batch_id)

    effective_mode = report_mode
    active_client: LLMClient | None = llm_client
    if report_mode == "offline":
        effective_mode = "offline"
        active_client = None
    elif report_mode == "auto":
        if isinstance(llm_client, OpenAICompatibleLLMClient) and not llm_client.is_configured():
            effective_mode = "offline"
            active_client = None
        else:
            effective_mode = "cloud_masked"
    elif report_mode == "local_llm":
        if isinstance(llm_client, OpenAICompatibleLLMClient):
            try:
                active_client = build_local_llm_client()
            except LLMConfigError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        effective_mode = "local_llm"

    try:
        report_data = generate_batch_report(
            batch_info=batch_info,
            summary=summary,
            alerts=alerts,
            llm_client=active_client,
            expenses=expenses,
            reconciliation=reconciliation,
            report_mode=effective_mode,
        )
    except LLMConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except LLMServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    resp_obj = BatchReportResponse(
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
        report_mode_used=str(report_data.get("report_mode_used", effective_mode)),
        sanitized_entities_count=int(report_data.get("sanitized_entities_count", 0)),
    )
    save_batch_report(db_path, batch_id, resp_obj.model_dump())
    return resp_obj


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
            split_payment_group_count=int(summary.get("split_payment_group_count", 0)),
            fee_adjusted_count=int(summary.get("fee_adjusted_count", 0)),
            tax_adjusted_count=int(summary.get("tax_adjusted_count", 0)),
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
    enable_tax_rate_matching: bool = False,
    enable_split_payment_matching: bool = False,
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
    vendor_name = _extract_primary_vendor(updated.get("details") or {})
    vh = (
        VendorHistorySummary(
            **get_vendor_history(
                db_path, vendor_name, exclude_batch_id=int(updated["batch_id"])
            )
        )
        if vendor_name
        else None
    )
    return AlertReviewResponse(**updated, vendor_history=vh)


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
    include_archived: bool = False,
    db_path: Path = Depends(get_db_path),
) -> BatchListResponse:
    """按 id 降序返回近期历史审计批次列表（默认仅在用批次，支持 include_archived=true 查看已归档批次）。"""
    init_db(db_path)
    rows = list_batches(db_path, limit=limit, include_archived=include_archived)
    return BatchListResponse(batches=[BatchListItem(**r) for r in rows])


@app.post(
    "/api/v1/batches/{batch_id}/archive",
    response_model=BatchArchiveResponse,
    tags=["审计排查"],
)
def archive_existing_batch(
    batch_id: int,
    payload: BatchArchiveRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> BatchArchiveResponse:
    """软归档指定审计批次（移出日常列表，完整保留数据并写入只追加留痕）。"""
    init_db(db_path)
    req = payload or BatchArchiveRequest()
    res = archive_batch(db_path, batch_id, operator=req.operator, reason=req.reason)
    if res is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return BatchArchiveResponse(**res)


@app.post(
    "/api/v1/batches/{batch_id}/restore",
    response_model=BatchArchiveResponse,
    tags=["审计排查"],
)
def restore_archived_batch(
    batch_id: int,
    payload: BatchArchiveRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> BatchArchiveResponse:
    """从归档箱恢复指定历史审计批次并写入只追加留痕。"""
    init_db(db_path)
    req = payload or BatchArchiveRequest()
    res = restore_batch(db_path, batch_id, operator=req.operator, reason=req.reason)
    if res is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return BatchArchiveResponse(**res)


@app.get(
    "/api/v1/batches/{batch_id}/audit-logs",
    response_model=BatchAuditLogsResponse,
    tags=["批次查询"],
)
def read_single_batch_audit_logs(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchAuditLogsResponse:
    """查询指定批次的生命周期留痕轨迹。"""
    init_db(db_path)
    logs = list_batch_audit_logs(db_path, batch_id=batch_id, limit=200)
    return BatchAuditLogsResponse(logs=[BatchAuditLogItem(**it) for it in logs])


@app.get(
    "/api/v1/audit-logs/batches",
    response_model=BatchAuditLogsResponse,
    tags=["批次查询"],
)
def read_all_batch_audit_logs(
    limit: int = 100,
    db_path: Path = Depends(get_db_path),
) -> BatchAuditLogsResponse:
    """查询全站批次生命周期不可变留痕日志。"""
    init_db(db_path)
    logs = list_batch_audit_logs(db_path, batch_id=None, limit=limit)
    return BatchAuditLogsResponse(logs=[BatchAuditLogItem(**it) for it in logs])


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


@app.post(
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


@app.post(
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

    storage_alerts, whitelist_exempt_count = _run_audit_rules_pipeline(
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


@app.get(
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


@app.get(
    "/api/v1/batches/{batch_id}/metadata",
    response_model=BatchMetadataResponse,
    tags=["审计排查"],
)
def read_batch_metadata(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchMetadataResponse:
    """读取批次持久化元数据（剔除记录、红字冲销、跳过程序、审计参数与白名单豁免数）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    meta = get_batch_metadata(db_path, batch_id)
    exempt_cnt = int((meta.get("audit_params") or {}).get("whitelist_exempt_count", 0))
    return BatchMetadataResponse(**meta, whitelist_exempt_count=exempt_cnt)


@app.get(
    "/api/v1/batches/{batch_id}/report",
    response_model=BatchReportResponse,
    tags=["风险简报"],
)
def read_saved_batch_report(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> BatchReportResponse:
    """读取已持久化保存的最新专项内部审计报告（无需重新调用模型）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    saved = get_batch_report(db_path, batch_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="该批次尚未保存已生成的审计报告")
    return BatchReportResponse(**saved)


@app.delete(
    "/api/v1/batches/{batch_id}",
    response_model=DeleteBatchResponse,
    tags=["审计排查"],
)
def remove_batch(
    batch_id: int,
    db_path: Path = Depends(get_db_path),
) -> DeleteBatchResponse:
    """删除指定历史审计批次及其全部关联数据。"""
    init_db(db_path)
    ok = delete_batch(db_path, batch_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    return DeleteBatchResponse(deleted=True, batch_id=batch_id)


@app.post(
    "/api/v1/batches/{batch_id}/reaudit",
    response_model=ReauditBatchResponse,
    tags=["审计排查"],
)
def reaudit_existing_batch(
    batch_id: int,
    payload: ReauditBatchRequest,
    db_path: Path = Depends(get_db_path),
) -> ReauditBatchResponse:
    """对已入库批次原地按新参数重新执行审计规则（无需重新上传文件）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    if payload.split_window_days < 1 or payload.split_window_days > 30:
        raise HTTPException(status_code=400, detail="split_window_days 必须在 1 到 30 之间")
    try:
        split_threshold = Decimal(str(payload.split_threshold))
        materiality_threshold = Decimal(str(payload.materiality_threshold))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="金额参数格式无效") from exc
    if split_threshold <= 0:
        raise HTTPException(status_code=400, detail="split_threshold 必须大于 0")
    if materiality_threshold < 0:
        raise HTTPException(status_code=400, detail="materiality_threshold 不能小于 0")
    if payload.outlier_method not in ("iqr", "log_iqr"):
        raise HTTPException(status_code=400, detail="outlier_method 仅支持 'iqr' 或 'log_iqr'")

    meta = get_batch_metadata(db_path, batch_id)
    prev_params = meta.get("audit_params") or {}
    has_vendor = bool(prev_params.get("has_vendor", True))
    has_date = bool(prev_params.get("has_date", True))
    has_note = bool(prev_params.get("has_note", True))

    paired_orig_keys: set[tuple[str, int]] = set()
    for pair in meta.get("reversal_pairs") or []:
        orig_vid = str(pair.get("original_voucher_id") or "").strip()
        orig_row = pair.get("original_row_number")
        if orig_vid and orig_row is not None:
            try:
                paired_orig_keys.add((orig_vid, int(orig_row)))
            except (TypeError, ValueError):
                pass

    raw_expenses = get_batch_expenses(db_path, batch_id)
    if paired_orig_keys:
        active_records = [
            rec
            for rec in raw_expenses
            if (str(rec.get("voucher_id") or "").strip(), int(rec.get("row_number", -1)))
            not in paired_orig_keys
        ]
    else:
        active_records = raw_expenses

    storage_alerts, whitelist_exempt_count = _run_audit_rules_pipeline(
        db_path,
        active_records,
        split_window_days=payload.split_window_days,
        split_threshold=split_threshold,
        materiality_threshold=materiality_threshold,
        enable_timing_rules=payload.enable_timing_rules,
        enable_keyword_rules=payload.enable_keyword_rules,
        enable_fuzzy_vendor=payload.enable_fuzzy_vendor,
        duplicate_date_tolerance=payload.duplicate_date_tolerance,
        outlier_method=payload.outlier_method,
        min_group_size=max(4, payload.min_group_size),
        exempt_travel_weekend=payload.exempt_travel_weekend,
        enable_near_threshold=payload.enable_near_threshold,
        near_threshold_min_count=payload.near_threshold_min_count,
        has_vendor=has_vendor,
        has_date=has_date,
        has_note=has_note,
    )
    saved_alerts = replace_batch_alerts(db_path, batch_id, storage_alerts)
    params_dict = {
        "split_window_days": payload.split_window_days,
        "materiality_threshold": str(materiality_threshold),
        "enable_timing_rules": payload.enable_timing_rules,
        "enable_keyword_rules": payload.enable_keyword_rules,
        "enable_fuzzy_vendor": payload.enable_fuzzy_vendor,
        "duplicate_date_tolerance": payload.duplicate_date_tolerance,
        "outlier_method": payload.outlier_method,
        "min_group_size": max(4, payload.min_group_size),
        "split_threshold": str(split_threshold),
        "exempt_travel_weekend": payload.exempt_travel_weekend,
        "enable_near_threshold": payload.enable_near_threshold,
        "near_threshold_min_count": payload.near_threshold_min_count,
        "whitelist_exempt_count": whitelist_exempt_count,
        "has_vendor": has_vendor,
        "has_date": has_date,
        "has_note": has_note,
    }
    save_batch_metadata(db_path, batch_id, audit_params=params_dict)
    return ReauditBatchResponse(
        batch_id=batch_id,
        alert_count=len(saved_alerts),
        alerts=_enrich_alerts_with_vendor_history(db_path, batch_id, saved_alerts),
        audit_params=params_dict,
        whitelist_exempt_count=whitelist_exempt_count,
    )


@app.post(
    "/api/v1/batches/{batch_id}/rerun-rules",
    response_model=ReauditBatchResponse,
    tags=["规则配置"],
)
def rerun_batch_rules(
    batch_id: int,
    payload: ReauditBatchRequest | None = Body(default=None),
    db_path: Path = Depends(get_db_path),
) -> ReauditBatchResponse:
    """调整分科目审批线/白名单/自定义敏感词后，基于原表重算当前批次疑点（无需重新上传文件）。"""
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    if payload is None:
        meta = get_batch_metadata(db_path, batch_id)
        p = meta.get("audit_params") or {}
        payload = ReauditBatchRequest(
            split_window_days=int(p.get("split_window_days", 3)),
            materiality_threshold=str(p.get("materiality_threshold", "500")),
            enable_timing_rules=bool(p.get("enable_timing_rules", True)),
            enable_keyword_rules=bool(p.get("enable_keyword_rules", True)),
            enable_fuzzy_vendor=bool(p.get("enable_fuzzy_vendor", True)),
            duplicate_date_tolerance=int(p.get("duplicate_date_tolerance", 1)),
            outlier_method=str(p.get("outlier_method", "log_iqr")),
            min_group_size=max(4, int(p.get("min_group_size", 5))),
            split_threshold=str(p.get("split_threshold", "5000")),
            exempt_travel_weekend=bool(p.get("exempt_travel_weekend", False)),
            enable_near_threshold=bool(p.get("enable_near_threshold", True)),
            near_threshold_min_count=int(p.get("near_threshold_min_count", 2)),
        )
    return reaudit_existing_batch(batch_id=batch_id, payload=payload, db_path=db_path)


# ==============================================================================
# v4.3 企业规则配置 CRUD（分科目审批线 / 长期白名单 / 自定义敏感词）
# ==============================================================================


@app.get(
    "/api/v1/rules/category-thresholds",
    response_model=CategoryThresholdsResponse,
    tags=["规则配置"],
)
def read_category_thresholds(
    db_path: Path = Depends(get_db_path),
) -> CategoryThresholdsResponse:
    init_db(db_path)
    rows = list_category_thresholds(db_path)
    return CategoryThresholdsResponse(
        items=[
            CategoryThresholdItem(
                category=r["category"],
                threshold_cents=r["threshold_cents"],
                threshold=f"{r['threshold']:.2f}",
                updated_at=r["updated_at"],
            )
            for r in rows
        ]
    )


@app.put(
    "/api/v1/rules/category-thresholds",
    response_model=CategoryThresholdItem,
    tags=["规则配置"],
)
def save_category_threshold(
    payload: CategoryThresholdUpsertRequest,
    db_path: Path = Depends(get_db_path),
) -> CategoryThresholdItem:
    init_db(db_path)
    try:
        dec_val = Decimal(str(payload.threshold).strip())
        saved = upsert_category_threshold(db_path, payload.category, dec_val)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CategoryThresholdItem(
        category=saved["category"],
        threshold_cents=saved["threshold_cents"],
        threshold=f"{saved['threshold']:.2f}",
        updated_at=saved["updated_at"],
    )


@app.delete(
    "/api/v1/rules/category-thresholds/{category}",
    tags=["规则配置"],
)
def remove_category_threshold_by_path(
    category: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_category_threshold(db_path, category)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到费用类别阈值：{category}")
    return {"deleted": True, "category": category}


@app.delete(
    "/api/v1/rules/category-thresholds",
    tags=["规则配置"],
)
def remove_category_threshold_by_query(
    category: str,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    return remove_category_threshold_by_path(category=category, db_path=db_path)


@app.get(
    "/api/v1/rules/whitelist",
    response_model=VendorWhitelistResponse,
    tags=["规则配置"],
)
def read_vendor_whitelist(
    db_path: Path = Depends(get_db_path),
) -> VendorWhitelistResponse:
    init_db(db_path)
    rows = list_vendor_whitelist(db_path)
    return VendorWhitelistResponse(items=[VendorWhitelistItem(**r) for r in rows])


@app.post(
    "/api/v1/rules/whitelist",
    response_model=VendorWhitelistItem,
    tags=["规则配置"],
)
def create_vendor_whitelist(
    payload: VendorWhitelistCreateRequest,
    db_path: Path = Depends(get_db_path),
) -> VendorWhitelistItem:
    init_db(db_path)
    try:
        saved = add_vendor_whitelist(
            db_path,
            vendor_name=payload.vendor_name,
            reason=payload.reason,
            added_by=payload.added_by,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return VendorWhitelistItem(**saved)


@app.delete(
    "/api/v1/rules/whitelist/{entry_id}",
    tags=["规则配置"],
)
def remove_vendor_whitelist(
    entry_id: int,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_vendor_whitelist(db_path, entry_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到白名单记录 id={entry_id}")
    return {"deleted": True, "id": entry_id}


@app.get(
    "/api/v1/rules/keywords",
    response_model=CustomKeywordsResponse,
    tags=["规则配置"],
)
def read_custom_keywords(
    db_path: Path = Depends(get_db_path),
) -> CustomKeywordsResponse:
    init_db(db_path)
    rows = list_custom_keywords(db_path)
    return CustomKeywordsResponse(items=[CustomKeywordItem(**r) for r in rows])


@app.post(
    "/api/v1/rules/keywords",
    response_model=CustomKeywordItem,
    tags=["规则配置"],
)
def create_custom_keyword(
    payload: CustomKeywordCreateRequest,
    db_path: Path = Depends(get_db_path),
) -> CustomKeywordItem:
    init_db(db_path)
    try:
        saved = add_custom_keyword(
            db_path,
            keyword=payload.keyword,
            risk_level=payload.risk_level,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return CustomKeywordItem(**saved)


@app.delete(
    "/api/v1/rules/keywords/{keyword_id}",
    tags=["规则配置"],
)
def remove_custom_keyword(
    keyword_id: int,
    db_path: Path = Depends(get_db_path),
) -> dict[str, Any]:
    init_db(db_path)
    ok = delete_custom_keyword(db_path, keyword_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"未找到自定义敏感词 id={keyword_id}")
    return {"deleted": True, "id": keyword_id}


# ==============================================================================
# v4.3 按部门严格隔离导出《审计问询单》
# ==============================================================================


@app.get(
    "/api/v1/batches/{batch_id}/inquiries/departments",
    response_model=InquiryDepartmentsResponse,
    tags=["审计问询单"],
)
def read_inquiry_departments(
    batch_id: int,
    include_excluded: bool = False,
    db_path: Path = Depends(get_db_path),
) -> InquiryDepartmentsResponse:
    init_db(db_path)
    if not batch_exists(db_path, batch_id):
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")
    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    depts = get_inquiry_departments(alerts, expenses, include_excluded=include_excluded)
    return InquiryDepartmentsResponse(
        batch_id=batch_id,
        departments=[InquiryDepartmentItem(**d) for d in depts],
    )


@app.get(
    "/api/v1/batches/{batch_id}/inquiries/export",
    tags=["审计问询单"],
)
def export_department_inquiries(
    batch_id: int,
    department: str | None = None,
    include_excluded: bool = False,
    db_path: Path = Depends(get_db_path),
) -> Response:
    """按部门严格隔离导出《审计问询单》：单部门返回 .xlsx，全部门/未指定返回分部门 .zip 打包。"""
    init_db(db_path)
    batch_info = get_batch(db_path, batch_id)
    if batch_info is None:
        raise HTTPException(status_code=404, detail=f"未找到批次 batch_id={batch_id}")

    alerts = get_batch_alerts(db_path, batch_id)
    expenses = get_batch_expenses(db_path, batch_id)
    target_dept = (department or "").strip()

    if target_dept and target_dept.upper() != "ALL":
        xlsx_bytes = build_department_inquiry_xlsx(
            batch_info=batch_info,
            department=target_dept,
            alerts=alerts,
            expenses=expenses,
            include_excluded=include_excluded,
        )
        utf8_name = quote(f"审计问询单_批次{batch_id}_{target_dept}.xlsx")
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="audit_inquiry_batch_{batch_id}.xlsx"; '
                    f"filename*=UTF-8''{utf8_name}"
                )
            },
        )

    zip_bytes = build_all_departments_inquiry_zip(
        batch_info=batch_info,
        alerts=alerts,
        expenses=expenses,
        include_excluded=include_excluded,
    )
    utf8_name = quote(f"审计问询单_批次{batch_id}_分部门打包.zip")
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="audit_inquiries_batch_{batch_id}.zip"; '
                f"filename*=UTF-8''{utf8_name}"
            )
        },
    )


# ==============================================================================
# v4.3 只追加复核留痕查询 & 往来单位跨批次历史风险计数
# ==============================================================================


@app.get(
    "/api/v1/alerts/{alert_id}/logs",
    response_model=AlertReviewLogsResponse,
    tags=["复核留痕"],
)
def read_alert_review_logs(
    alert_id: int,
    db_path: Path = Depends(get_db_path),
) -> AlertReviewLogsResponse:
    """只读查询指定疑点的不可变复核轨迹。"""
    init_db(db_path)
    if get_alert_by_id(db_path, alert_id) is None:
        raise HTTPException(status_code=404, detail=f"未找到告警 alert_id={alert_id}")
    logs = get_alert_review_logs(db_path, alert_id)
    return AlertReviewLogsResponse(
        alert_id=alert_id,
        logs=[ReviewLogItem(**r) for r in logs],
    )


@app.get(
    "/api/v1/vendors/history",
    response_model=VendorHistorySummary,
    tags=["持续审计"],
)
def read_vendor_history(
    vendor_name: str,
    exclude_batch_id: int | None = None,
    db_path: Path = Depends(get_db_path),
) -> VendorHistorySummary:
    """按规范化往来单位名查询非当前历史批次中被“确认为发现”的次数与批次数。"""
    init_db(db_path)
    hist = get_vendor_history(db_path, vendor_name=vendor_name, exclude_batch_id=exclude_batch_id)
    return VendorHistorySummary(**hist)


# 单端口合体托管：若已构建 web/dist，直接由 FastAPI 托管现代 React 工作台
_WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"
if (_WEB_DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(_WEB_DIST_DIR / "assets")),
        name="web-assets",
    )


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str):
    if full_path.startswith(("api/", "docs", "redoc", "openapi.json", "health")):
        raise HTTPException(status_code=404, detail="Not Found")
    index_file = _WEB_DIST_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=404,
            detail="前端静态资源尚未构建，请先运行 npm run build",
        )
    candidate = (_WEB_DIST_DIR / full_path).resolve()
    if (
        full_path
        and candidate.is_file()
        and _WEB_DIST_DIR.resolve() in candidate.parents
    ):
        return FileResponse(str(candidate))
    return FileResponse(str(index_file))
