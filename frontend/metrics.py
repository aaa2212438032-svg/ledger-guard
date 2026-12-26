"""前端纯计算与财务去重指标层（只用 Python 标准库 + Decimal，与后端完全解耦）。

核心财务规则：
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
    """按凭证去重计算全局与各部门的未见异常金额、例外事项涉及金额（风险敞口）、按日走势与 Top 3 优先队列。"""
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

    # Top 3 重点关注审计疑点队列：高风险优先，其次按涉险金额降序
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
    """判断未命中告警的流水是否属于低于重要性水平而不作为重点疑点的周末小额记录（纯通用规则）。"""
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
    return False


_VOUCHER_RULE_WEIGHTS: dict[str, int] = {
    "duplicate_claims": 45,
    "keyword_red_flags": 40,
    "split_approvals": 35,
    "split_approvals_window": 35,
    "amount_outliers": 30,
    "timing_anomalies": 20,
}

_RISK_LEVEL_LABEL_MAP: dict[str, str] = {
    "CRITICAL": "重大风险",
    "HIGH": "高风险",
    "MEDIUM": "中风险",
}


def build_voucher_investigation_queue(
    expenses: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    reconciliation: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """构建凭证级 360° 原地核查队列（v3.5）。

    聚合逻辑：
    - 按 `voucher_id` 聚合该凭证命中的全部告警、原始流水信息及银企对账状态；
    - 0-100 综合风险分：规则基础权重 + 多规则协同(+15/条) + 银企 BOOK_ONLY/AMOUNT_MISMATCH(+20)，封顶 100；
    - 提取白盒可解释证据（实体归一化变体、对数 IQR 上边缘阈值等）；
    - 按综合风险分降序、金额降序排列。
    """
    expense_by_voucher = {
        str(e.get("voucher_id", "")): e for e in expenses if e.get("voucher_id")
    }
    recon_by_voucher: dict[str, dict[str, Any]] = {}
    if isinstance(reconciliation, dict):
        for r_item in reconciliation.get("items") or []:
            vid = str(r_item.get("voucher_id") or "").strip()
            if vid:
                recon_by_voucher[vid] = r_item

    alerts_by_voucher: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for alert in alerts:
        vouchers = list(dict.fromkeys(extract_alert_voucher_ids(alert)))
        for vid in vouchers:
            if vid:
                alerts_by_voucher[vid].append(alert)

    queue: list[dict[str, Any]] = []
    for vid, v_alerts in alerts_by_voucher.items():
        exp = expense_by_voucher.get(vid, {})
        amt = Decimal(str(exp.get("amount", "0.00"))) if exp else Decimal("0.00")

        # 计算去重规则列表与综合风险分
        unique_rules: list[str] = []
        rule_labels: list[str] = []
        explain_tags: list[str] = []
        review_statuses: list[str] = []

        for alert in v_alerts:
            r_name = str(alert.get("rule_name", "unknown"))
            r_label, _ = get_rule_meta(r_name)
            if r_name not in unique_rules:
                unique_rules.append(r_name)
                rule_labels.append(r_label)
            review_statuses.append(str(alert.get("review_status") or "PENDING"))

            details = alert.get("details") or {}
            # 提取实体归一化白盒标签
            vendors_inv = details.get("vendors_involved") or (details.get("group") or {}).get("vendors_involved")
            canonical_v = details.get("canonical_vendor") or (details.get("group") or {}).get("vendor")
            if isinstance(vendors_inv, list) and len(vendors_inv) >= 2 and canonical_v:
                tag = f"实体归一化：{' / '.join(str(x) for x in vendors_inv)} → {canonical_v}"
                if tag not in explain_tags:
                    explain_tags.append(tag)

            # 提取 log_iqr 阈值白盒标签（保留「对数 IQR 阈值」以兼容既有测试断言）
            if details.get("method") == "log_iqr" and details.get("upper_bound") is not None:
                try:
                    ub = Decimal(str(details["upper_bound"])).quantize(Decimal("0.01"))
                    tag = f"对数 IQR 阈值 ¥{ub:,.2f}"
                except Exception:
                    tag = f"对数 IQR 阈值 ¥{details['upper_bound']}"
                if tag not in explain_tags:
                    explain_tags.append(tag)

        base_score = sum(_VOUCHER_RULE_WEIGHTS.get(r, 20) for r in unique_rules)
        synergy_bonus = 15 * (len(unique_rules) - 1) if len(unique_rules) >= 2 else 0
        recon_item = recon_by_voucher.get(vid)
        recon_status = str(recon_item.get("match_status", "")) if recon_item else None
        recon_bonus = 20 if recon_status in ("BOOK_ONLY", "AMOUNT_MISMATCH") else 0
        final_score = min(100, base_score + synergy_bonus + recon_bonus)

        if final_score >= 75:
            risk_level = "CRITICAL"
        elif final_score >= 45:
            risk_level = "HIGH"
        else:
            risk_level = "MEDIUM"

        # 汇总复核状态：任一待核查 -> PENDING；否则任一确认异常 -> CONFIRMED；否则 FALSE_POSITIVE
        if "PENDING" in review_statuses:
            agg_review = "PENDING"
        elif "CONFIRMED" in review_statuses:
            agg_review = "CONFIRMED"
        else:
            agg_review = "FALSE_POSITIVE"

        # 备选部门 / 日期 / 行号
        first_details = v_alerts[0].get("details") or {}
        dept_val = str(
            exp.get("department")
            or first_details.get("department")
            or (first_details.get("group") or {}).get("department")
            or "—"
        )
        date_val = str(exp.get("expense_date") or first_details.get("expense_date") or "—")
        row_val = exp.get("row_number")
        if row_val is None:
            rns = extract_alert_row_numbers(v_alerts[0])
            row_val = rns[0] if rns else "—"

        queue.append(
            {
                "voucher_id": vid,
                "risk_score": final_score,
                "risk_level": risk_level,
                "risk_level_label": _RISK_LEVEL_LABEL_MAP.get(risk_level, "中风险"),
                "amount": amt,
                "department": dept_val,
                "category": str(exp.get("category") or first_details.get("category") or "—"),
                "vendor": str(exp.get("vendor") or first_details.get("vendor") or "—"),
                "expense_date": date_val,
                "row_number": row_val,
                "note": str(exp.get("note") or ""),
                "rules_hit": unique_rules,
                "rule_labels": rule_labels,
                "rule_count": len(unique_rules),
                "alerts": v_alerts,
                "alert_count": len(v_alerts),
                "review_status": agg_review,
                "recon_item": recon_item,
                "recon_status": recon_status,
                "explain_tags": explain_tags,
            }
        )

    queue.sort(key=lambda item: (-item["risk_score"], -item["amount"], item["voucher_id"]))
    return queue


def summarize_finding_review_status(
    alert_ids: list[Any],
    alerts_all: list[dict[str, Any]],
) -> str:
    """根据发现关联的 alert_ids 实时汇总当前复核状态文案（供行动计划表动态联动）。"""
    id_set = {int(aid) for aid in (alert_ids or []) if aid is not None}
    if not id_set:
        return "待复核"

    matched = [a for a in alerts_all if a.get("id") is not None and int(a["id"]) in id_set]
    if not matched:
        return "待复核"

    confirmed = sum(1 for a in matched if a.get("review_status") == "CONFIRMED")
    excluded = sum(1 for a in matched if a.get("review_status") == "FALSE_POSITIVE")
    pending = len(matched) - confirmed - excluded

    if pending == 0:
        return "已全部复核"
    if confirmed == 0 and excluded == 0:
        return "待复核"

    parts: list[str] = []
    if confirmed > 0:
        parts.append(f"确认发现 {confirmed}")
    if excluded > 0:
        parts.append(f"排除 {excluded}")
    if pending > 0:
        parts.append(f"待复核 {pending}")
    return " · ".join(parts)


def group_consolidated_reconciliation(
    recon_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """从银企对账明细中提取同一 `bank_tx_id` 对应 >= 2 笔 `MATCHED` 报销的 N 对 1 合并付款组。"""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in recon_items:
        if str(item.get("match_status", "")) != "MATCHED":
            continue
        btx = str(item.get("bank_tx_id") or "").strip()
        if btx:
            grouped[btx].append(item)

    results: list[dict[str, Any]] = []
    for btx, members in grouped.items():
        if len(members) < 2:
            continue
        total_book = sum(
            (Decimal(str(m.get("book_amount", "0.00"))) for m in members),
            start=Decimal("0.00"),
        )
        total_bank = sum(
            (Decimal(str(m.get("bank_amount", "0.00"))) for m in members),
            start=Decimal("0.00"),
        )
        total_diff = (total_book - total_bank).quantize(Decimal("0.01"))
        first = members[0]
        results.append(
            {
                "bank_tx_id": btx,
                "tx_date": str(first.get("tx_date") or "—"),
                "counterparty": str(first.get("counterparty") or first.get("vendor") or "—"),
                "bundle_size": len(members),
                "total_book_amount": total_book.quantize(Decimal("0.01")),
                "total_bank_amount": total_bank.quantize(Decimal("0.01")),
                "total_diff_amount": total_diff,
                "expenses": [
                    {
                        "voucher_id": str(m.get("voucher_id") or "—"),
                        "expense_date": str(m.get("expense_date") or "—"),
                        "book_amount": Decimal(str(m.get("book_amount", "0.00"))).quantize(Decimal("0.01")),
                    }
                    for m in members
                ],
            }
        )

    results.sort(key=lambda g: (g["tx_date"], g["bank_tx_id"]))
    return results
