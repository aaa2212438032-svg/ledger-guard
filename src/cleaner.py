"""数据清洗与体检模块：只使用 Python 标准库。

核心职责：
1. 用 utf-8-sig 编码读取 CSV（防止 Excel 导出的文件表头带 BOM 隐形字符）。
2. 对文本字段去除首尾空格，用 Decimal 精确校验金额（避免浮点数精度误差）。
3. 遇到单行脏数据时不崩溃，明确拆成 clean_records 和 dirty_records 两组返回。
"""

from __future__ import annotations

import csv
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


def _strip_invisible_chars(value: Any) -> str:
    """去除首尾空白及全部隐形 Unicode 格式字符（如零宽空格 \\u200b、BOM \\ufeff、NBSP \\u00a0）。"""
    if value is None:
        return ""
    text = str(value).replace("\u00a0", " ")
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return text.strip()

# 参与后续审计校验的关键字段
REQUIRED_TEXT_FIELDS = (
    "voucher_id",
    "expense_date",
    "department",
    "category",
    "vendor",
)


# 常见中文财务/报销表头别名映射（不破坏原英文标准表头）
_EXPENSE_HEADER_ALIASES: dict[str, str] = {
    "凭证号": "voucher_id",
    "凭证字号": "voucher_id",
    "单据编号": "voucher_id",
    "报销单号": "voucher_id",
    "日期": "expense_date",
    "记账日期": "expense_date",
    "报销日期": "expense_date",
    "发生日期": "expense_date",
    "业务日期": "expense_date",
    "部门": "department",
    "费用部门": "department",
    "所属部门": "department",
    "成本中心": "department",
    "费用类别": "category",
    "科目": "category",
    "科目名称": "category",
    "费用类型": "category",
    "项目类别": "category",
    "往来单位": "vendor",
    "供应商": "vendor",
    "收款方": "vendor",
    "客商名称": "vendor",
    "辅助核算-客商": "vendor",
    "辅助核算": "vendor",
    "客商": "vendor",
    "对方单位": "vendor",
    "金额": "amount",
    "报销金额": "amount",
    "借方金额": "amount",
    "本币金额": "amount",
    "发生额": "amount",
    "摘要": "note",
    "备注": "note",
    "事由": "note",
    "费用说明": "note",
    "说明": "note",
}


def _normalize_expense_header(raw_header: Any) -> str:
    text = "" if raw_header is None else str(raw_header).strip()
    return _EXPENSE_HEADER_ALIASES.get(text, text)


def clean_rows(
    raw_rows: list[tuple[int, dict[str, Any]]],
    allow_reversals: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """对内存中的原始行列表进行清洗与体检。

    参数:
        raw_rows: 元素为 (原始行号 row_number, 行字典 row_dict) 的列表。
                  读取 CSV/Excel 时表头是第 1 行，数据行从第 2 行开始编号。
        allow_reversals: 是否允许合法红字冲销凭证（必填字段完整且 amount < 0）。
                         默认 False，100% 兼容旧行为。

    返回:
        (clean_records, dirty_records)
        - clean_records: 合法记录列表（保留 row_number，amount 为 Decimal）
        - dirty_records: 问题记录列表（含 row_number、voucher_id、reasons 错误原因列表）
    """
    clean_records: list[dict[str, Any]] = []
    dirty_records: list[dict[str, Any]] = []

    for row_number, raw_row in raw_rows:
        # 1. 统一清洗表头别名与文本字段：剥离隐形零宽字符与首尾空格；缺失值转空字符串
        cleaned = {
            _normalize_expense_header(key): _strip_invisible_chars(value)
            for key, value in raw_row.items()
            if key is not None
        }
        voucher_id = cleaned.get("voucher_id", "")
        reasons: list[str] = []

        # 2. 校验关键字段是否为空 + 真实日历日期校验（拦截 2026-02-30 等非法日历日期）
        for field in REQUIRED_TEXT_FIELDS:
            if not cleaned.get(field):
                reasons.append(f"关键字段为空: {field}")

        exp_date_val = cleaned.get("expense_date", "")
        if exp_date_val:
            try:
                date.fromisoformat(exp_date_val)
            except ValueError:
                reasons.append(f"日期格式非法: {exp_date_val}")

        # 3. 校验金额字段（使用 Decimal 避免浮点误差，如 0.1 + 0.2 != 0.3）
        raw_amount = cleaned.get("amount", "")
        amount_decimal: Decimal | None = None
        is_reversal = False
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
                elif amount_decimal == 0:
                    reasons.append(f"金额小于等于0: {amount_decimal}")
                elif amount_decimal < 0:
                    if allow_reversals:
                        is_reversal = True
                    else:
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
            if is_reversal:
                cleaned["is_reversal"] = True
            clean_records.append(cleaned)

    return clean_records, dirty_records


def split_clean_and_reversals(
    records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """将清洗后的合法记录拆分为正常正数记录与红字冲销负数记录。"""
    positives: list[dict[str, Any]] = []
    reversals: list[dict[str, Any]] = []
    for rec in records:
        amt = rec.get("amount")
        if isinstance(amt, Decimal) and amt < 0:
            reversals.append(rec)
        else:
            positives.append(rec)
    return positives, reversals


def _format_excel_cell(value: Any) -> str:
    """容错转换 Excel 单元格值为字符串，避免日期带时间、凭证号带 .0 或数字变科学计数法。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return str(value)
        if value.is_integer():
            return str(int(value))
        return format(Decimal(str(value)), "f")
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value).strip()


def load_and_clean_csv(
    csv_path: str | Path,
    allow_reversals: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从 CSV 文件读取报销流水并完成清洗体检（支持中文表头别名与可选红字冲销识别）。"""
    path = Path(csv_path)
    raw_rows: list[tuple[int, dict[str, Any]]] = []

    # utf-8-sig 会自动剥离 Excel CSV 开头的 BOM 隐形字符
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        # 表头占第 1 行，数据行从第 2 行开始
        for row_number, row in enumerate(reader, start=2):
            raw_rows.append((row_number, row))

    return clean_rows(raw_rows, allow_reversals=allow_reversals)


def load_and_clean_excel(
    xlsx_path: str | Path,
    allow_reversals: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从 Excel（.xlsx）首个工作表读取报销流水并完成清洗校验（支持中文表头别名）。"""
    import openpyxl

    path = Path(xlsx_path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(rows_iter)
        except StopIteration:
            return clean_rows([], allow_reversals=allow_reversals)

        headers = [_format_excel_cell(cell).strip() for cell in header_row]
        raw_rows: list[tuple[int, dict[str, Any]]] = []

        for row_number, values in enumerate(rows_iter, start=2):
            formatted = [_format_excel_cell(v) for v in values]
            if not any(cell.strip() for cell in formatted):
                continue
            row_dict = {
                headers[idx]: (formatted[idx] if idx < len(formatted) else "")
                for idx in range(len(headers))
                if headers[idx]
            }
            raw_rows.append((row_number, row_dict))
    finally:
        wb.close()

    return clean_rows(raw_rows, allow_reversals=allow_reversals)


def load_and_clean_file(
    file_path: str | Path,
    allow_reversals: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按文件扩展名统一分发至 CSV 或 Excel 清洗入口。"""
    suffix = Path(file_path).suffix.lower()
    if suffix == ".xlsx":
        return load_and_clean_excel(file_path, allow_reversals=allow_reversals)
    if suffix == ".csv":
        return load_and_clean_csv(file_path, allow_reversals=allow_reversals)
    raise ValueError(f"不支持的文件格式: {suffix or '<无后缀>'}")
