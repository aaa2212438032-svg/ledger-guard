"""异常排查规则模块（v0.1 仅实现第 1 条规则：重复报销检测）。"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any


def detect_duplicate_claims(clean_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """检测完全重复的报销单据。

    判定口径：
        将 (expense_date, vendor, amount) 组合作为复合键（指纹），
        用字典分组统计。同一指纹出现次数 >= 2 时，视为疑似重复报销。

    返回:
        结构化告警列表，每条包含：
        - fingerprint: 指纹信息字典（expense_date、vendor、amount）
        - count: 重复次数
        - voucher_ids: 涉及的所有凭证号列表
        - row_numbers: 涉及的所有原始行号列表
    """
    groups: dict[tuple[str, str, Decimal], list[dict[str, Any]]] = defaultdict(list)

    for record in clean_records:
        key = (record["expense_date"], record["vendor"], record["amount"])
        groups[key].append(record)

    alerts: list[dict[str, Any]] = []
    for (expense_date, vendor, amount), items in groups.items():
        if len(items) >= 2:
            # 按原始行号排序，方便核对表格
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

    # 按日期、供应商、金额排序，保证每次输出顺序稳定
    alerts.sort(
        key=lambda a: (
            a["fingerprint"]["expense_date"],
            a["fingerprint"]["vendor"],
            a["fingerprint"]["amount"],
        )
    )
    return alerts
