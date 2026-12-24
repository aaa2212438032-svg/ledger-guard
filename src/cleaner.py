"""数据清洗与体检模块：只使用 Python 标准库。

核心职责：
1. 用 utf-8-sig 编码读取 CSV（防止 Excel 导出的文件表头带 BOM 隐形字符）。
2. 对文本字段去除首尾空格，用 Decimal 精确校验金额（避免浮点数精度误差）。
3. 遇到单行脏数据时不崩溃，明确拆成 clean_records 和 dirty_records 两组返回。
"""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# 参与后续审计校验的关键字段
REQUIRED_TEXT_FIELDS = (
    "voucher_id",
    "expense_date",
    "department",
    "category",
    "vendor",
)


def clean_rows(raw_rows: list[tuple[int, dict[str, Any]]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """对内存中的原始行列表进行清洗与体检。

    参数:
        raw_rows: 元素为 (原始行号 row_number, 行字典 row_dict) 的列表。
                  读取 CSV 时表头是第 1 行，数据行从第 2 行开始编号。

    返回:
        (clean_records, dirty_records)
        - clean_records: 合法记录列表（保留 row_number，amount 为 Decimal）
        - dirty_records: 问题记录列表（含 row_number、voucher_id、reasons 错误原因列表）
    """
    clean_records: list[dict[str, Any]] = []
    dirty_records: list[dict[str, Any]] = []

    for row_number, raw_row in raw_rows:
        # 1. 统一清洗文本字段：去掉首尾多余空格；缺失值统一转成空字符串
        cleaned = {
            key: ("" if value is None else str(value).strip())
            for key, value in raw_row.items()
            if key is not None
        }
        voucher_id = cleaned.get("voucher_id", "")
        reasons: list[str] = []

        # 2. 校验关键字段是否为空
        for field in REQUIRED_TEXT_FIELDS:
            if not cleaned.get(field):
                reasons.append(f"关键字段为空: {field}")

        # 3. 校验金额字段（使用 Decimal 避免浮点误差，如 0.1 + 0.2 != 0.3）
        raw_amount = cleaned.get("amount", "")
        amount_decimal: Decimal | None = None
        if not raw_amount:
            reasons.append("金额缺失")
        else:
            try:
                amount_decimal = Decimal(raw_amount)
            except InvalidOperation:
                reasons.append(f"金额非数字: {raw_amount}")
            else:
                if not amount_decimal.is_finite():
                    reasons.append(f"金额非有效数字: {raw_amount}")
                elif amount_decimal <= 0:
                    reasons.append(f"金额小于等于0: {amount_decimal}")

        # 4. 分流：有任何错误原因则隔离进 dirty_records，否则放入 clean_records
        if reasons:
            dirty_records.append(
                {
                    "row_number": row_number,
                    "voucher_id": voucher_id or "<缺失>",
                    "reasons": reasons,
                    "raw": cleaned,
                }
            )
        else:
            cleaned["amount"] = amount_decimal
            cleaned["row_number"] = row_number
            clean_records.append(cleaned)

    return clean_records, dirty_records


def load_and_clean_csv(csv_path: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从 CSV 文件读取报销流水并完成清洗体检。"""
    path = Path(csv_path)
    raw_rows: list[tuple[int, dict[str, Any]]] = []

    # utf-8-sig 会自动剥离 Excel CSV 开头的 BOM 隐形字符
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        # 表头占第 1 行，数据行从第 2 行开始
        for row_number, row in enumerate(reader, start=2):
            raw_rows.append((row_number, row))

    return clean_rows(raw_rows)
