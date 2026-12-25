"""前端纯计算与财务去重指标层（只用 Python 标准库 + Decimal，与后端完全解耦）。

核心财务口径：
- 涉险金额（风险敞口）严格按 `voucher_id`（缺失时回退 `row_number`）去重汇总，
  同一张凭证同时命中多条规则时，金额只计入一次，杜绝重复统计。
- 所有金额计算均使用 `Decimal`，严禁退回 `float` 产生精度漂移。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from frontend.styles import get_rule_meta

SEVERITY_RANK = {"high": 0, "medium": 1, "clean": 2}


def extract_alert_voucher_ids(alert: dict[str, Any]) -> list[str]:
    """从单条告警结构中提取涉及的全部凭证号列表。"""
    details = alert.get("details") or {}
    if isinstance(details.get("voucher_ids"), list):
        return [str(v) for v in details["voucher_ids"] if v is not None]
    if details.get("voucher_id"):
        return [str(details["voucher_id"])]
    return []


def extract_alert_row_numbers(alert: dict[str, Any]) -> list[int]:
    """从单条告警结构中提取涉及的全部原始行号列表。"""
    details = alert.get("details") or {}
    if isinstance(details.get("row_numbers"), list):
        return [int(r) for r in details["row_numbers"] if r is not None]
    if details.get("row_number") is not None:
        return [int(details["row_number"])]
    return []


def estimate_alert_amount(
    alert: dict[str, Any],
    expense_by_voucher: dict[str, dict[str, Any]],
) -> Decimal:
    """计算单条告警对应的精确涉险金额（优先按去重凭证从真实流水中累加）。"""
    vouchers = list(dict.fromkeys(extract_alert_voucher_ids(alert)))
    if vouchers and all(v in expense_by_voucher for v in vouchers):
        return sum(
            (Decimal(str(expense_by_voucher[v].get("amount", "0.00"))) for v in vouchers),
            start=Decimal("0.00"),
        )

    details = alert.get("details") or {}
    if details.get("total_amount") is not None:
        return Decimal(str(details["total_amount"]))
    if details.get("amount") is not None:
        return Decimal(str(details["amount"]))
    fp = details.get("fingerprint") or {}
    if fp.get("amount") is not None:
        count = int(details.get("count") or len(vouchers) or 1)
        return Decimal(str(fp["amount"])) * Decimal(count)
    return Decimal("0.00")


def calculate_risk_exposure(
    expenses: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    selected_departments: list[str] | None = None,
) -> dict[str, Any]:
    """按凭证去重计算全局与各部门的合规金额、涉险金额（风险敞口）、按日走势与 Top 3 优先队列。"""
    dept_filter = set(selected_departments) if selected_departments is not None else None
    filtered_expenses = [
        e for e in expenses if dept_filter is None or str(e.get("department", "")) in dept_filter
    ]

    expense_by_voucher: dict[str, dict[str, Any]] = {}
    expense_by_row: dict[int, dict[str, Any]] = {}
    for exp in filtered_expenses:
        vid = str(exp.get("voucher_id", ""))
        rn = int(exp.get("row_number", 0))
        if vid:
            expense_by_voucher[vid] = exp
        if rn:
            expense_by_row[rn] = exp

    # 记录每张涉险凭证命中的全部规则（按凭证键去重）
    flagged_rules_by_key: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    dept_alert_counts: dict[str, int] = defaultdict(int)
    high_alert_count = 0
    medium_alert_count = 0
    relevant_alerts: list[dict[str, Any]] = []

    for alert in alerts:
        rule_name = str(alert.get("rule_name", ""))
        rule_label, severity = get_rule_meta(rule_name)
        vouchers = extract_alert_voucher_ids(alert)
        rows = extract_alert_row_numbers(alert)

        matched_expenses: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for vid in vouchers:
            if vid in expense_by_voucher and vid not in seen_keys:
                matched_expenses.append(expense_by_voucher[vid])
                seen_keys.add(vid)
        if not matched_expenses:
            for rn in rows:
                if rn in expense_by_row:
                    exp = expense_by_row[rn]
                    k = str(exp.get("voucher_id") or f"row:{rn}")
                    if k not in seen_keys:
                        matched_expenses.append(exp)
                        seen_keys.add(k)

        # 如果启用了部门筛选且本条告警涉及的凭证全不在筛选部门内，则跳过
        if dept_filter is not None and expenses and not matched_expenses:
            details = alert.get("details") or {}
            fallback_dept = details.get("department") or (details.get("group") or {}).get("department")
            if fallback_dept and str(fallback_dept) not in dept_filter:
                continue
            if not fallback_dept and (vouchers or rows):
                continue

        relevant_alerts.append(alert)
        if severity == "high":
            high_alert_count += 1
        elif severity == "medium":
            medium_alert_count += 1

        alert_depts: set[str] = set()
        for exp in matched_expenses:
            key = str(exp.get("voucher_id") or f"row:{exp.get('row_number')}")
            if (rule_name, rule_label, severity) not in flagged_rules_by_key[key]:
                flagged_rules_by_key[key].append((rule_name, rule_label, severity))
            dept = str(exp.get("department", ""))
            if dept:
                alert_depts.add(dept)

        for dept in alert_depts:
            dept_alert_counts[dept] += 1

    # 汇总全局、各部门、各日期的真实金额（每张涉险凭证只计一次！）
    total_amount = Decimal("0.00")
    risk_amount = Decimal("0.00")
    dept_stats: dict[str, dict[str, Any]] = {}
    daily_stats: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"total_amount": Decimal("0.00"), "risk_amount": Decimal("0.00")}
    )

    for exp in filtered_expenses:
        amt = Decimal(str(exp.get("amount", "0.00")))
        dept = str(exp.get("department", "未知部门"))
        exp_date = str(exp.get("expense_date", ""))
        key = str(exp.get("voucher_id") or f"row:{exp.get('row_number')}")
        is_flagged = key in flagged_rules_by_key

        total_amount += amt
        if is_flagged:
            risk_amount += amt

        if dept not in dept_stats:
            dept_stats[dept] = {
                "department": dept,
                "expense_count": 0,
                "total_amount": Decimal("0.00"),
                "compliant_amount": Decimal("0.00"),
                "risk_amount": Decimal("0.00"),
                "alert_count": 0,
            }
        dept_stats[dept]["expense_count"] += 1
        dept_stats[dept]["total_amount"] += amt
        if is_flagged:
            dept_stats[dept]["risk_amount"] += amt
        else:
            dept_stats[dept]["compliant_amount"] += amt

        if exp_date:
            daily_stats[exp_date]["total_amount"] += amt
            if is_flagged:
                daily_stats[exp_date]["risk_amount"] += amt

    for dept, stat in dept_stats.items():
        stat["alert_count"] = dept_alert_counts.get(dept, 0)

    department_breakdown = sorted(
        dept_stats.values(),
        key=lambda item: (-item["total_amount"], item["department"]),
    )
    daily_trend = [
        {
            "date": d_str,
            "total_amount": vals["total_amount"],
            "risk_amount": vals["risk_amount"],
        }
        for d_str, vals in sorted(daily_stats.items(), key=lambda pair: pair[0])
    ]

    risk_ratio = (
        (risk_amount / total_amount * Decimal("100")).quantize(Decimal("0.1"))
        if total_amount > 0
        else Decimal("0.0")
    )

    # Top 3 高危待查优先队列：高危优先，其次按涉险金额降序
    priority_items: list[dict[str, Any]] = []
    for alert in relevant_alerts:
        rule_name = str(alert.get("rule_name", ""))
        rule_label, severity = get_rule_meta(rule_name)
        vouchers = extract_alert_voucher_ids(alert)
        rows = extract_alert_row_numbers(alert)
        amt = estimate_alert_amount(alert, expense_by_voucher)

        dept_name = "—"
        for v in vouchers:
            if v in expense_by_voucher:
                dept_name = str(expense_by_voucher[v].get("department", "—"))
                break
        if dept_name == "—":
            details = alert.get("details") or {}
            dept_name = str(
                details.get("department")
                or (details.get("group") or {}).get("department")
                or "—"
            )

        priority_items.append(
            {
                "rule_name": rule_name,
                "rule_label": rule_label,
                "severity": severity,
                "department": dept_name,
                "voucher_ids": vouchers,
                "row_numbers": rows,
                "amount": amt,
                "summary": str(alert.get("summary", "")),
            }
        )

    priority_items.sort(
        key=lambda item: (SEVERITY_RANK.get(item["severity"], 1), -item["amount"])
    )

    return {
        "total_amount": total_amount,
        "risk_amount": risk_amount,
        "compliant_amount": total_amount - risk_amount,
        "risk_ratio": risk_ratio,
        "flagged_voucher_count": len(flagged_rules_by_key),
        "high_alert_count": high_alert_count,
        "medium_alert_count": medium_alert_count,
        "relevant_alerts": relevant_alerts,
        "flagged_rules_by_key": dict(flagged_rules_by_key),
        "department_breakdown": department_breakdown,
        "daily_trend": daily_trend,
        "top_priority_risks": priority_items[:3],
    }


def is_low_amount_denoised_candidate(
    expense: dict[str, Any],
    materiality_threshold: Decimal,
    enable_timing_rules: bool,
) -> bool:
    """判断未命中告警的流水是否属于低于重要性门槛而被降噪的周末小额记录。"""
    if materiality_threshold <= 0:
        return False
    amt = Decimal(str(expense.get("amount", "0.00")))
    if amt >= materiality_threshold:
        return False
    if enable_timing_rules:
        try:
            d = date.fromisoformat(str(expense.get("expense_date", "")))
            if d.weekday() >= 5:
                return True
        except ValueError:
            pass
    note = str(expense.get("note", ""))
    if "低额" in note and "噪音" in note:
        return True
    return False
