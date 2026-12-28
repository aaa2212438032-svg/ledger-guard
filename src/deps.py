"""FastAPI 共享依赖注入与跨域编排辅助函数。

保持所有路由器通过同一 `get_db_path` / `get_llm_client` 函数对象注入依赖，
确保测试中的 `app.dependency_overrides[get_db_path]` 与 `get_llm_client` 生效。
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.llm_client import LLMClient, OpenAICompatibleLLMClient
from src.rules import (
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_keyword_red_flags,
    detect_near_threshold_approvals,
    detect_split_approvals,
    detect_timing_anomalies,
    filter_whitelisted_records,
)
from src.schemas import (
    AlertItem,
    ReconciliationItem,
    ReconciliationResponse,
    ReconciliationSummary,
    VendorHistorySummary,
)
from src.storage import (
    get_category_threshold_map,
    get_vendor_history_batch,
    get_whitelisted_normalized_set,
    list_custom_keywords,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = Path(
    os.getenv("LEDGER_GUARD_DB_PATH") or str(PROJECT_ROOT / "data" / "ledger_guard.db")
)


def get_db_path() -> Path:
    """获取当前请求的 SQLite 数据库路径（测试时可通过 dependency_overrides 覆盖）。"""
    return DEFAULT_DB_PATH


def get_llm_client() -> LLMClient:
    """获取大模型客户端实例（测试时可通过 dependency_overrides 注入 FakeLLMClient）。"""
    return OpenAICompatibleLLMClient()


def adapt_alerts_for_storage(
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


def extract_primary_vendor(details: dict[str, Any]) -> str:
    """从告警 details 结构中提取主要往来单位名称。"""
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


def enrich_alerts_with_vendor_history(
    db_path: Path,
    batch_id: int,
    alerts: list[dict[str, Any]],
) -> list[AlertItem]:
    """批量关联往来单位跨历史批次“确认为发现”计数。"""
    vendors = [
        v for v in (extract_primary_vendor(al.get("details") or {}) for al in alerts) if v
    ]
    history_map = get_vendor_history_batch(db_path, vendors, exclude_batch_id=batch_id)
    enriched: list[AlertItem] = []
    for al in alerts:
        vendor_name = extract_primary_vendor(al.get("details") or {})
        vh = (
            VendorHistorySummary(**history_map[vendor_name.lower()])
            if vendor_name and vendor_name.lower() in history_map
            else None
        )
        enriched.append(AlertItem(**al, vendor_history=vh))
    return enriched


def run_audit_rules_pipeline(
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
    storage_alerts = adapt_alerts_for_storage(
        duplicate_alerts,
        split_alerts,
        outlier_alerts,
        timing_alerts=timing_alerts,
        keyword_alerts=keyword_alerts,
        near_threshold_alerts=near_threshold_alerts,
    )
    return storage_alerts, whitelist_exempt_count


def format_reconciliation_response(
    data: dict[str, Any],
    dirty_bank_rows: int = 0,
) -> ReconciliationResponse:
    """将数据库/引擎返回的银企对账结构序列化为标准 ReconciliationResponse。"""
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
