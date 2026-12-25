"""异常排查规则模块（v2.1：重复报销 + 跨日滑动窗口拆单 + 重要性过滤 IQR 尖峰 + 时间异常 + 摘要红旗词）。

全部仅使用 Python 标准库（calendar、collections、datetime、decimal），
金额计算与统计全程使用 Decimal，严禁退回 float。
"""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

DEFAULT_RED_FLAG_KEYWORDS: tuple[str, ...] = (
    "无票",
    "冲销",
    "调账",
    "礼品",
    "口头批准",
    "暂估",
)


def _parse_iso_date(date_str: str) -> date | None:
    """安全解析 YYYY-MM-DD 日期字符串，格式不合法时返回 None。"""
    try:
        return date.fromisoformat(str(date_str).strip())
    except ValueError:
        return None


def detect_duplicate_claims(clean_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """规则 1：检测完全重复的报销单据。

    判定口径：
        将 (expense_date, vendor, amount) 组合作为复合键（指纹），
        用字典分组统计。同一指纹出现次数 >= 2 时，视为疑似重复报销。
    """
    groups: dict[tuple[str, str, Decimal], list[dict[str, Any]]] = defaultdict(list)

    for record in clean_records:
        key = (record["expense_date"], record["vendor"], record["amount"])
        groups[key].append(record)

    alerts: list[dict[str, Any]] = []
    for (expense_date, vendor, amount), items in groups.items():
        if len(items) >= 2:
            sorted_items = sorted(items, key=lambda r: r["row_number"])
            alerts.append(
                {
                    "fingerprint": {
                        "expense_date": expense_date,
                        "vendor": vendor,
                        "amount": amount,
                    },
                    "count": len(sorted_items),
                    "voucher_ids": [item["voucher_id"] for item in sorted_items],
                    "row_numbers": [item["row_number"] for item in sorted_items],
                }
            )

    alerts.sort(
        key=lambda a: (
            a["fingerprint"]["expense_date"],
            a["fingerprint"]["vendor"],
            a["fingerprint"]["amount"],
        )
    )
    return alerts


def detect_split_approvals(
    clean_records: list[dict[str, Any]],
    threshold: Decimal = Decimal("5000"),
    min_count: int = 2,
    window_days: int = 1,
) -> list[dict[str, Any]]:
    """规则 2：检测疑似拆单绕过审批线（支持同日与跨日滑动窗口）。

    参数:
        clean_records: 清洗后的合法记录列表
        threshold: 单笔审批线阈值（默认 Decimal("5000")）
        min_count: 触发拆单的最少笔数（默认 2）
        window_days: 滑动时间窗口天数（默认 1 天即“同日拆单”，保证 v0.1 100% 向后兼容；
                     当 window_days > 1 时，检测连续 N 天内 end_date - start_date < timedelta(days=N) 的跨日拆单）
    """
    if window_days <= 1:
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for record in clean_records:
            if record["amount"] < threshold:
                key = (record["expense_date"], record["department"], record["vendor"])
                groups[key].append(record)

        alerts: list[dict[str, Any]] = []
        for (expense_date, department, vendor), items in groups.items():
            if len(items) < min_count:
                continue
            total_amount = sum((item["amount"] for item in items), start=Decimal("0"))
            if total_amount >= threshold:
                sorted_items = sorted(items, key=lambda r: r["row_number"])
                alerts.append(
                    {
                        "group": {
                            "expense_date": expense_date,
                            "department": department,
                            "vendor": vendor,
                        },
                        "count": len(sorted_items),
                        "total_amount": total_amount,
                        "threshold": threshold,
                        "voucher_ids": [item["voucher_id"] for item in sorted_items],
                        "row_numbers": [item["row_number"] for item in sorted_items],
                    }
                )

        alerts.sort(
            key=lambda a: (
                a["group"]["expense_date"],
                a["group"]["department"],
                a["group"]["vendor"],
            )
        )
        return alerts

    # 跨日滑动时间窗口模式（window_days > 1）
    dept_vendor_groups: dict[tuple[str, str], list[tuple[date, dict[str, Any]]]] = defaultdict(list)
    for record in clean_records:
        if record["amount"] >= threshold:
            continue
        parsed_date = _parse_iso_date(record["expense_date"])
        if parsed_date is None:
            continue
        key = (record["department"], record["vendor"])
        dept_vendor_groups[key].append((parsed_date, record))

    max_span = timedelta(days=window_days)
    alerts = []

    for (department, vendor), dated_items in dept_vendor_groups.items():
        if len(dated_items) < min_count:
            continue
        dated_items.sort(key=lambda pair: (pair[0], pair[1]["row_number"]))

        # 收集所有满足条件的极大滑动窗口
        candidates: list[tuple[frozenset[tuple[int, str]], list[tuple[date, dict[str, Any]]]]] = []
        n = len(dated_items)
        right = 0
        for left in range(n):
            start_dt = dated_items[left][0]
            if right < left:
                right = left
            while right + 1 < n and (dated_items[right + 1][0] - start_dt) < max_span:
                right += 1

            window_slice = dated_items[left : right + 1]
            if len(window_slice) < min_count:
                continue
            total_amount = sum((rec["amount"] for _, rec in window_slice), start=Decimal("0"))
            if total_amount >= threshold:
                sig = frozenset((rec["row_number"], rec["voucher_id"]) for _, rec in window_slice)
                candidates.append((sig, window_slice))

        # 去重：移除与其他候选完全相同或被严格包含的子窗口，防止连续多笔重复刷屏
        deduped: list[tuple[frozenset[tuple[int, str]], list[tuple[date, dict[str, Any]]]]] = []
        for idx, (sig, window_slice) in enumerate(candidates):
            is_dominated = False
            for other_idx, (other_sig, _) in enumerate(candidates):
                if other_idx == idx:
                    continue
                if sig < other_sig or (sig == other_sig and other_idx < idx):
                    is_dominated = True
                    break
            if not is_dominated:
                deduped.append((sig, window_slice))

        for _, window_slice in deduped:
            sorted_items = sorted((rec for _, rec in window_slice), key=lambda r: r["row_number"])
            start_str = window_slice[0][0].isoformat()
            end_str = window_slice[-1][0].isoformat()
            date_label = start_str if start_str == end_str else f"{start_str} ~ {end_str}"
            total_amount = sum((item["amount"] for item in sorted_items), start=Decimal("0"))
            alerts.append(
                {
                    "group": {
                        "expense_date": date_label,
                        "start_date": start_str,
                        "end_date": end_str,
                        "window_days": window_days,
                        "department": department,
                        "vendor": vendor,
                    },
                    "count": len(sorted_items),
                    "total_amount": total_amount,
                    "threshold": threshold,
                    "voucher_ids": [item["voucher_id"] for item in sorted_items],
                    "row_numbers": [item["row_number"] for item in sorted_items],
                }
            )

    alerts.sort(
        key=lambda a: (
            a["group"].get("start_date", a["group"]["expense_date"]),
            a["group"]["department"],
            a["group"]["vendor"],
        )
    )
    return alerts


def _decimal_percentile_linear(sorted_values: list[Decimal], p: Decimal) -> Decimal:
    """使用纯 Decimal 线性插值计算分位数（与 Excel PERCENTILE.INC 口径一致）。"""
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]

    pos = Decimal(n - 1) * p
    lower_idx = int(pos)
    upper_idx = lower_idx + 1 if lower_idx + 1 < n else lower_idx
    fraction = pos - Decimal(lower_idx)
    return sorted_values[lower_idx] + (sorted_values[upper_idx] - sorted_values[lower_idx]) * fraction


def detect_amount_outliers(
    clean_records: list[dict[str, Any]],
    iqr_multiplier: Decimal = Decimal("1.5"),
    min_group_size: int = 4,
    materiality_threshold: Decimal = Decimal("0"),
) -> list[dict[str, Any]]:
    """规则 3：按费用类别使用 IQR 四分位距检测大额异常尖峰（支持重要性水平降噪）。

    判定口径：
        1. 按 category（费用类别）分组，组内记录数 < min_group_size 时跳过；
        2. 计算 Q1、Q3、IQR = Q3 - Q1 及 upper_bound = Q3 + iqr_multiplier * IQR；
        3. 仅当 amount > upper_bound 且 amount >= materiality_threshold 时产出告警。
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in clean_records:
        groups[record["category"]].append(record)

    alerts: list[dict[str, Any]] = []
    for category, items in groups.items():
        if len(items) < min_group_size:
            continue

        sorted_amounts = sorted(item["amount"] for item in items)
        q1 = _decimal_percentile_linear(sorted_amounts, Decimal("0.25"))
        q3 = _decimal_percentile_linear(sorted_amounts, Decimal("0.75"))
        iqr = q3 - q1
        upper_bound = q3 + iqr_multiplier * iqr

        for item in items:
            if item["amount"] > upper_bound and item["amount"] >= materiality_threshold:
                alerts.append(
                    {
                        "category": category,
                        "voucher_id": item["voucher_id"],
                        "row_number": item["row_number"],
                        "expense_date": item["expense_date"],
                        "department": item["department"],
                        "vendor": item["vendor"],
                        "amount": item["amount"],
                        "q1": q1,
                        "q3": q3,
                        "iqr": iqr,
                        "upper_bound": upper_bound,
                        "materiality_threshold": materiality_threshold,
                    }
                )

    alerts.sort(key=lambda a: (a["category"], -a["amount"], a["row_number"]))
    return alerts


def detect_timing_anomalies(
    clean_records: list[dict[str, Any]],
    period_end_days: int = 3,
    period_end_min_amount: Decimal = Decimal("2000"),
    materiality_threshold: Decimal = Decimal("0"),
) -> list[dict[str, Any]]:
    """规则 4：时间维度异常检测（非工作日入账 + 月末突击大额报销）。

    判定口径（单笔金额均需 >= materiality_threshold）：
        1. 非工作日入账：周六（5）或周日（6）；
        2. 期末突击大额：落在当月最后 period_end_days 天内（通过 calendar.monthrange 精确计算大小月与闰年）
           且金额 >= period_end_min_amount。
    """
    weekday_names = {5: "周六", 6: "周日"}
    alerts: list[dict[str, Any]] = []

    for record in clean_records:
        amount = record["amount"]
        if amount < materiality_threshold:
            continue

        parsed_date = _parse_iso_date(record["expense_date"])
        if parsed_date is None:
            continue

        reasons: list[str] = []
        is_weekend = parsed_date.weekday() >= 5
        if is_weekend:
            reasons.append(f"非工作日入账（{weekday_names[parsed_date.weekday()]}）")

        last_day = calendar.monthrange(parsed_date.year, parsed_date.month)[1]
        days_to_end = last_day - parsed_date.day
        is_period_end = (
            period_end_days > 0
            and days_to_end < period_end_days
            and amount >= period_end_min_amount
        )
        if is_period_end:
            reasons.append(f"月末最后 {period_end_days} 天大额报销（>= {period_end_min_amount:.2f}）")

        if reasons:
            alerts.append(
                {
                    "voucher_id": record["voucher_id"],
                    "row_number": record["row_number"],
                    "expense_date": record["expense_date"],
                    "department": record["department"],
                    "category": record["category"],
                    "vendor": record["vendor"],
                    "amount": amount,
                    "is_weekend": is_weekend,
                    "is_period_end": is_period_end,
                    "reasons": reasons,
                }
            )

    alerts.sort(key=lambda a: (a["expense_date"], a["row_number"]))
    return alerts


def detect_keyword_red_flags(
    clean_records: list[dict[str, Any]],
    keywords: tuple[str, ...] = DEFAULT_RED_FLAG_KEYWORDS,
) -> list[dict[str, Any]]:
    """规则 5：摘要/备注敏感词红旗检测。"""
    alerts: list[dict[str, Any]] = []
    valid_keywords = tuple(kw for kw in keywords if kw)

    for record in clean_records:
        note = str(record.get("note", ""))
        matched = [kw for kw in valid_keywords if kw in note]
        if matched:
            alerts.append(
                {
                    "voucher_id": record["voucher_id"],
                    "row_number": record["row_number"],
                    "expense_date": record["expense_date"],
                    "department": record["department"],
                    "category": record["category"],
                    "vendor": record["vendor"],
                    "amount": record["amount"],
                    "note": note,
                    "matched_keywords": matched,
                }
            )

    alerts.sort(key=lambda a: (a["expense_date"], a["row_number"]))
    return alerts
