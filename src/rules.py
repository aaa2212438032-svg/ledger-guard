"""异常排查规则模块（v0.1.2：重复报销 + 疑似拆单 + IQR 大额异常尖峰）。

全部仅使用 Python 标准库，金额计算与统计全程使用 Decimal，避免浮点误差。
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any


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
) -> list[dict[str, Any]]:
    """规则 2：检测疑似拆单绕过审批线。

    分组维度：
        (expense_date, department, vendor) —— 同一天 + 同部门 + 同供应商。

    判定口径：
        1. 只筛选单笔金额严格小于 threshold 的记录参与分组；
        2. 同组内记录数 >= min_count 且合计金额 >= threshold 时触发告警；
        3. 全程使用 Decimal 累加，严禁 float 精度误差。
    """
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
) -> list[dict[str, Any]]:
    """规则 3：按费用类别使用 IQR 四分位距检测大额异常尖峰。

    判定口径：
        1. 按 category（费用类别）分组，组内记录数 < min_group_size 时跳过；
        2. 计算 Q1（25% 分位）、Q3（75% 分位）、IQR = Q3 - Q1；
        3. 计算上边缘 upper_bound = Q3 + iqr_multiplier * IQR；
        4. 严格筛选 amount > upper_bound 的记录（确保 IQR == 0 时正常值不误报）。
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
            if item["amount"] > upper_bound:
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
                    }
                )

    alerts.sort(key=lambda a: (a["category"], -a["amount"], a["row_number"]))
    return alerts
