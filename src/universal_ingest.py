"""v3.9 万能账表导入、智能表头识别、值级清洗归一化与缺列降级分析引擎。

核心能力：
1. 按文件魔数与内容特征自动识别：.xlsx/.xlsm（含合并单元格展开与多 Sheet）、老版二进制 .xls（xlrd）、
   伪装为 .xls 的 HTML 表格（标准库 html.parser）、以及多编码/多分隔符 .csv/.tsv/.txt。
2. 前 30 行智能表头定位、汇总/页脚行剥离与原表合计 vs 明细汇总试算核对（纯 Decimal）。
3. 会计金额（¥/￥/$/千分位/括号负数/尾置负号/借贷分列）与多格式日期归一化。
4. 三阶字段自动映射（历史模板 → 扩展中英文别名 → 样本值特征推断）。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

CENT_QUANT = Decimal("0.01")
_EXCEL_EPOCH = date(1899, 12, 30)

_OLE2_MAGIC = b"\xD0\xCF\x11\xE0"
_ZIP_MAGIC = b"PK\x03\x04"

EXPENSE_TARGET_FIELDS: tuple[str, ...] = (
    "voucher_id",
    "expense_date",
    "department",
    "category",
    "vendor",
    "amount",
    "debit_amount",
    "credit_amount",
    "note",
)

BANK_TARGET_FIELDS: tuple[str, ...] = (
    "bank_tx_id",
    "tx_date",
    "counterparty",
    "amount",
    "debit_amount",
    "credit_amount",
    "ref_voucher_id",
    "memo",
)

_EXPENSE_ALIASES: dict[str, tuple[str, ...]] = {
    "voucher_id": ("voucher_id", "凭证号", "凭证字号", "单据编号", "报销单号", "凭证编号", "流水编号", "单号", "doc_no", "voucher"),
    "expense_date": ("expense_date", "日期", "记账日期", "报销日期", "发生日期", "业务日期", "凭证日期", "制单日期", "date", "posting_date"),
    "department": ("department", "部门", "费用部门", "所属部门", "成本中心", "承担部门", "部门名称", "dept", "cost_center"),
    "category": ("category", "费用类别", "科目", "科目名称", "费用类型", "项目类别", "费用项目", "明细科目", "会计科目", "expense_type"),
    "vendor": (
        "vendor",
        "往来单位",
        "供应商",
        "收款方",
        "客商名称",
        "辅助核算-客商",
        "往来客商",
        "辅助核算",
        "客商",
        "对方单位",
        "商户名称",
        "收款单位",
        "对方户名",
        "supplier",
        "merchant",
    ),
    "amount": ("amount", "金额", "报销金额", "本币金额", "发生额", "含税金额", "实报金额", "金额(元)", "金额（元）", "total_amount"),
    "debit_amount": ("debit_amount", "借方金额", "借方发生额", "借方", "支出金额", "支出", "debit"),
    "credit_amount": ("credit_amount", "贷方金额", "贷方发生额", "贷方", "收入金额", "冲回金额", "credit"),
    "note": ("note", "摘要", "备注", "事由", "费用说明", "说明", "用途", "描述", "description", "memo", "remark"),
}

_BANK_ALIASES: dict[str, tuple[str, ...]] = {
    "bank_tx_id": ("bank_tx_id", "银行流水号", "流水号", "交易流水号", "回单号", "银行回单号", "网银流水号", "tx_id"),
    "tx_date": ("tx_date", "交易日期", "记账日期", "日期", "付款日期", "起息日", "交易时间", "date"),
    "counterparty": ("counterparty", "往来单位", "对方户名", "收款方", "收款人", "对手方", "对方单位", "付款方户名", "opponent"),
    "amount": ("amount", "金额", "交易金额", "实付金额", "发生额", "付款金额", "支出金额", "金额(元)", "金额（元）"),
    "debit_amount": ("debit_amount", "借方发生额", "支出金额", "借方金额", "付款金额", "支出", "debit"),
    "credit_amount": ("credit_amount", "贷方发生额", "收入金额", "贷方金额", "收款金额", "收入", "credit"),
    "ref_voucher_id": ("ref_voucher_id", "关联凭证号", "凭证号", "附言凭证号", "业务编号", "客户参考号", "ref_no"),
    "memo": ("memo", "摘要", "用途", "附言", "备注", "交易备注", "交易附言", "note"),
}

_SUMMARY_KEYWORDS: tuple[str, ...] = (
    "本年累计",
    "年度累计",
    "本月合计",
    "本期合计",
    "季度小计",
    "过次页",
    "承前页",
    "总合计",
    "总计",
    "合计",
    "小计",
    "累计",
    "财务总监",
    "制表人",
    "审批人",
    "审核人",
    "复核人",
    "打印日期",
)
_SUMMARY_COUNT_RE = re.compile(r"共\s*\d+\s*笔")


def _summary_total_priority(label: str) -> int:
    """汇总行作为原表总合计（source_total）的优先级：本年累计/总计 > 合计 > 月度/季度小计 > 过次页。"""
    if label in ("本年累计", "年度累计", "总合计", "总计"):
        return 4
    if label == "合计":
        return 3
    if label in ("本月合计", "本期合计", "季度小计", "小计", "累计"):
        return 2
    if label in ("过次页", "承前页"):
        return 1
    return 0


def _strip_invisible(text: str) -> str:
    """剥离全部隐形 Unicode 格式控制字符（如零宽空格 \\u200b、BOM \\ufeff）与不间断空格 \\u00a0。"""
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf").replace("\u00a0", " ")


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if val != val or val in (float("inf"), float("-inf")):
            return str(val)
        if val.is_integer():
            return str(int(val))
        return format(Decimal(str(val)), "f")
    if isinstance(val, Decimal):
        return format(val, "f")
    text = unicodedata.normalize("NFKC", _strip_invisible(str(val))).strip()
    return text


def normalize_id_str(raw: Any) -> str:
    """长编号/凭证号保护：去掉数字读入产生的末尾 .0 与多余空白。"""
    text = _clean_text(raw)
    if re.fullmatch(r"\d+\.0+", text):
        return text.split(".", 1)[0]
    return text


def normalize_amount_str(raw: Any) -> str | None:
    """归一化财务金额字符串为精确 Decimal 字符串，支持货币符号、千分位、括号负数、尾置负号与零宽字符清洗。"""
    if raw is None:
        return None
    text = unicodedata.normalize("NFKC", _strip_invisible(str(raw))).strip()
    if not text or text in ("-", "--", "—", "N/A", "n/a", "null", "None"):
        return None

    is_negative = False
    # 会计括号负数：(1,280.00)
    if text.startswith("(") and text.endswith(")"):
        is_negative = True
        text = text[1:-1].strip()
    # 尾置负号：1,280.00-
    elif text.endswith("-") and not text.startswith("-"):
        is_negative = True
        text = text[:-1].strip()

    # 剥离常见货币标记与千分位分隔符
    text = re.sub(r"(?i)(RMB|CNY|USD|HKD|EUR|¥|￥|\$|元|,\s*|,)", "", text)
    text = text.replace(" ", "")
    if not text:
        return None
    if text.startswith("+"):
        text = text[1:]
    if text.startswith("-"):
        is_negative = not is_negative
        text = text[1:]

    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    if is_negative:
        dec = -dec
    return format(dec.quantize(CENT_QUANT, rounding=ROUND_HALF_UP), "f")


def normalize_date_str(raw: Any) -> str | None:
    """归一化多格式日期（ISO / 斜杠 / 点号 / 中文年月日 / YYYYMMDD / Excel 序列号）。"""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date().isoformat()
    if isinstance(raw, date):
        return raw.isoformat()

    text = unicodedata.normalize("NFKC", _strip_invisible(str(raw))).strip()
    if not text:
        return None

    # 直接 ISO 或含时间前缀
    iso_m = re.match(r"^(\d{4})[-/\.](\d{1,2})[-/\.](\d{1,2})(?:\D.*)?$", text)
    if iso_m:
        try:
            return date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3))).isoformat()
        except ValueError:
            return None

    # 中文日期：2026年11月08日
    cn_m = re.match(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?", text)
    if cn_m:
        try:
            return date(int(cn_m.group(1)), int(cn_m.group(2)), int(cn_m.group(3))).isoformat()
        except ValueError:
            return None

    # 紧凑 8 位：20261108
    if re.fullmatch(r"\d{8}", text):
        try:
            return date(int(text[:4]), int(text[4:6]), int(text[6:8])).isoformat()
        except ValueError:
            return None

    # Excel 数字序列日期（合理范围 30000 ~ 65000，对应约 1982–2077）
    if re.fullmatch(r"\d{5}(?:\.\d+)?", text):
        serial = float(text)
        if 30000 <= serial <= 65000:
            try:
                return (_EXCEL_EPOCH + timedelta(days=int(serial))).isoformat()
            except ValueError:
                return None

    return None


class _HTMLTableParser(HTMLParser):
    """用 Python 标准库 html.parser 解析伪装为 .xls 的 HTML 表格（支持基础 colspan/rowspan）。"""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._in_row = False
        self._in_cell = False
        self._cell_parts: list[str] = []
        self._cell_colspan = 1
        self._cell_rowspan = 1
        self._cur_table: list[list[str]] = []
        self._cur_row: list[str] = []
        self._rowspans: dict[int, tuple[int, str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "table":
            self._in_table = True
            self._cur_table = []
            self._rowspans = {}
        elif t == "tr" and self._in_table:
            self._in_row = True
            self._cur_row = []
            self._flush_active_rowspans()
        elif t in ("td", "th") and self._in_row:
            self._in_cell = True
            self._cell_parts = []
            try:
                self._cell_colspan = max(1, int(attr_map.get("colspan", "1") or "1"))
            except ValueError:
                self._cell_colspan = 1
            try:
                self._cell_rowspan = max(1, int(attr_map.get("rowspan", "1") or "1"))
            except ValueError:
                self._cell_rowspan = 1

    def _flush_active_rowspans(self) -> None:
        col_idx = len(self._cur_row)
        while col_idx in self._rowspans:
            rem, val = self._rowspans[col_idx]
            self._cur_row.append(val)
            if rem <= 1:
                del self._rowspans[col_idx]
            else:
                self._rowspans[col_idx] = (rem - 1, val)
            col_idx = len(self._cur_row)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._in_cell = False
            self._flush_active_rowspans()
            text = _clean_text("".join(self._cell_parts))
            start_col = len(self._cur_row)
            for offset in range(self._cell_colspan):
                self._cur_row.append(text)
                if self._cell_rowspan > 1:
                    self._rowspans[start_col + offset] = (self._cell_rowspan - 1, text)
        elif t == "tr" and self._in_row:
            self._flush_active_rowspans()
            self._in_row = False
            if any(c.strip() for c in self._cur_row):
                self._cur_table.append(self._cur_row)
        elif t == "table" and self._in_table:
            self._in_table = False
            if self._cur_table:
                self.tables.append(self._cur_table)


def _decode_text_bytes(file_bytes: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5"):
        try:
            return file_bytes.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别文件文本编码，请另存为 UTF-8 或 GBK 格式后重试")


def _detect_delimiter(sample_text: str, filename: str) -> str:
    if filename.lower().endswith(".tsv"):
        return "\t"
    try:
        dialect = csv.Sniffer().sniff(sample_text[:4096], delimiters=",\t;|")
        return dialect.delimiter
    except csv.Error:
        first_line = sample_text.splitlines()[0] if sample_text.splitlines() else ""
        if "\t" in first_line:
            return "\t"
        if ";" in first_line and "," not in first_line:
            return ";"
        return ","


def _score_sheet_rows(rows: list[list[str]]) -> float:
    non_empty_rows = [r for r in rows if any(c.strip() for c in r)]
    if not non_empty_rows:
        return 0.0
    widths = [sum(1 for c in r if c.strip()) for r in non_empty_rows[:50]]
    avg_w = sum(widths) / len(widths)
    max_w = max(widths) if widths else 1
    stability = avg_w / max_w if max_w > 0 else 0.0
    return round(len(non_empty_rows) * max(avg_w, 1.0) * (0.5 + 0.5 * stability), 2)


def read_tabular_sheets(file_bytes: bytes, filename: str = "") -> dict[str, Any]:
    """按魔数与内容特征自动探测格式并读取全部可见 Sheet（展开合并单元格）。"""
    lower_name = (filename or "").lower()
    head = file_bytes[:512]
    head_text_lower = head.decode("latin-1", errors="ignore").lower()

    sheets: list[dict[str, Any]] = []
    detected_format = "csv"

    # 1. HTML 伪装 .xls/.xlsx
    if "<table" in head_text_lower or "<html" in head_text_lower or lower_name.endswith((".htm", ".html")):
        detected_format = "html_xls"
        text, _ = _decode_text_bytes(file_bytes)
        parser = _HTMLTableParser()
        parser.feed(text)
        if not parser.tables:
            raise ValueError("未在 HTML 表格文件中找到有效 <table> 内容")
        for idx, tbl in enumerate(parser.tables, start=1):
            sheets.append({"name": f"表格{idx}", "rows": tbl, "has_merged_cells": False, "score": _score_sheet_rows(tbl)})

    # 2. 新版 Excel (.xlsx / .xlsm) — 魔数 PK\x03\x04
    elif file_bytes.startswith(_ZIP_MAGIC) or lower_name.endswith((".xlsx", ".xlsm")):
        import openpyxl

        detected_format = "xlsx"
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        try:
            for ws in wb.worksheets:
                if getattr(ws, "sheet_state", "visible") != "visible":
                    continue
                has_merged = len(ws.merged_cells.ranges) > 0
                # 展开合并单元格并填充左上角值
                for merged_range in list(ws.merged_cells.ranges):
                    top_left_val = ws.cell(merged_range.min_row, merged_range.min_col).value
                    ws.unmerge_cells(str(merged_range))
                    for r in range(merged_range.min_row, merged_range.max_row + 1):
                        for c in range(merged_range.min_col, merged_range.max_col + 1):
                            ws.cell(r, c).value = top_left_val

                rows: list[list[str]] = []
                for row_vals in ws.iter_rows(values_only=True):
                    cleaned_row = [_clean_text(v) for v in row_vals]
                    rows.append(cleaned_row)
                # 去掉尾部全空行
                while rows and not any(c.strip() for c in rows[-1]):
                    rows.pop()
                sheets.append(
                    {
                        "name": str(ws.title),
                        "rows": rows,
                        "has_merged_cells": has_merged,
                        "score": _score_sheet_rows(rows),
                    }
                )
        finally:
            wb.close()

    # 3. 老版二进制 Excel (.xls) — OLE2 魔数
    elif file_bytes.startswith(_OLE2_MAGIC) or lower_name.endswith(".xls"):
        import xlrd

        detected_format = "xls"
        wb = xlrd.open_workbook(file_contents=file_bytes)
        for s_idx in range(wb.nsheets):
            sh = wb.sheet_by_index(s_idx)
            if sh.visibility != 0:
                continue
            rows = []
            for r_idx in range(sh.nrows):
                r_vals: list[str] = []
                for c_idx in range(sh.ncols):
                    cell = sh.cell(r_idx, c_idx)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        dt_tuple = xlrd.xldate_as_tuple(cell.value, wb.datemode)
                        r_vals.append(f"{dt_tuple[0]:04d}-{dt_tuple[1]:02d}-{dt_tuple[2]:02d}")
                    elif cell.ctype == xlrd.XL_CELL_EMPTY:
                        r_vals.append("")
                    else:
                        r_vals.append(_clean_text(cell.value))
                rows.append(r_vals)
            while rows and not any(c.strip() for c in rows[-1]):
                rows.pop()
            sheets.append({"name": str(sh.name), "rows": rows, "has_merged_cells": False, "score": _score_sheet_rows(rows)})

    # 4. 文本表格 (.csv / .tsv / .txt) —— 遇未闭合双引号（如 15"显示器）自动降级 QUOTE_NONE 容错解析
    else:
        text, enc = _decode_text_bytes(file_bytes)
        delim = _detect_delimiter(text, filename)
        detected_format = "tsv" if delim == "\t" else f"csv({enc})"
        try:
            reader = csv.reader(io.StringIO(text), delimiter=delim)
            rows = [[_clean_text(c) for c in row] for row in reader]
        except csv.Error:
            reader = csv.reader(io.StringIO(text), delimiter=delim, quoting=csv.QUOTE_NONE)
            rows = [[_clean_text(c) for c in row] for row in reader]
        while rows and not any(c.strip() for c in rows[-1]):
            rows.pop()
        sheets.append({"name": "默认工作表", "rows": rows, "has_merged_cells": False, "score": _score_sheet_rows(rows)})

    if not sheets:
        raise ValueError("未读取到任何可见工作表或有效数据")

    best_idx = max(range(len(sheets)), key=lambda i: sheets[i]["score"])
    return {
        "detected_format": detected_format,
        "recommended_sheet": sheets[best_idx]["name"],
        "sheets": sheets,
    }


def detect_header_row(rows: list[list[str]], file_kind: str = "expense") -> int:
    """扫描前 30 行定位真正的表头行（返回 0-indexed 行号）。"""
    aliases = _EXPENSE_ALIASES if file_kind == "expense" else _BANK_ALIASES
    all_kw = {kw.lower() for kws in aliases.values() for kw in kws}

    best_idx = 0
    best_score = -1.0
    limit = min(len(rows), 30)

    for idx in range(limit):
        row = rows[idx]
        non_empty = [c.strip() for c in row if c.strip()]
        unique_non_empty = list(dict.fromkeys(c.lower() for c in non_empty))
        # 横向合并抬头行展开后所有单元格文字完全相同（唯一值仅 1 个），绝不可能是表头行
        if len(unique_non_empty) < 2:
            continue

        text_ratio = sum(1 for c in unique_non_empty if normalize_amount_str(c) is None and normalize_date_str(c) is None) / len(unique_non_empty)
        kw_hits = sum(
            1 for c in unique_non_empty
            if c in all_kw or any(k in c for k in ("日期", "金额", "部门", "凭证", "科目", "单位", "流水", "摘要", "借方", "贷方", "收款", "成本中心"))
        )

        # 看紧随其后的最多 3 行数据特征
        data_bonus = 0.0
        for d_idx in range(idx + 1, min(len(rows), idx + 4)):
            d_non_empty = [c.strip() for c in rows[d_idx] if c.strip()]
            if not d_non_empty:
                continue
            has_num = any(normalize_amount_str(c) is not None for c in d_non_empty)
            has_dt = any(normalize_date_str(c) is not None for c in d_non_empty)
            if has_num:
                data_bonus += 1.5
            if has_dt:
                data_bonus += 1.5

        score = len(unique_non_empty) * 1.2 + text_ratio * 3.0 + kw_hits * 4.5 + data_bonus
        if score > best_score:
            best_score = score
            best_idx = idx

    return best_idx


def compute_header_signature(headers: list[str]) -> str:
    """对规范化表头集合计算稳定哈希，用于匹配历史保存的导入映射模板。"""
    normed = sorted({unicodedata.normalize("NFKC", str(h or "")).strip().lower() for h in headers if str(h or "").strip()})
    raw = "|".join(normed).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def infer_column_mapping(
    headers: list[str],
    sample_rows: list[list[str]],
    file_kind: str = "expense",
    saved_template: dict[str, Any] | None = None,
) -> dict[str, dict[str, str]]:
    """三阶字段自动映射：历史模板 → 扩展中英文别名 → 样本值特征推断。"""
    target_fields = EXPENSE_TARGET_FIELDS if file_kind == "expense" else BANK_TARGET_FIELDS
    aliases = _EXPENSE_ALIASES if file_kind == "expense" else _BANK_ALIASES
    mapping: dict[str, dict[str, str]] = {
        f: {"source_col": "", "confidence": "NONE", "reason": "未匹配"}
        for f in target_fields
    }
    used_cols: set[str] = set()
    clean_headers = [str(h or "").strip() for h in headers]

    # Tier 0：命中历史保存的映射模板
    if saved_template and isinstance(saved_template.get("mapping"), dict):
        tpl_map = saved_template["mapping"]
        for field in target_fields:
            src_col = str(tpl_map.get(field) or "").strip()
            if src_col and src_col in clean_headers and src_col not in used_cols:
                mapping[field] = {
                    "source_col": src_col,
                    "confidence": "HIGH",
                    "reason": f"命中历史模板「{saved_template.get('template_name', '')}」",
                }
                used_cols.add(src_col)
        return mapping

    # Tier 1：中英文别名词典匹配
    for field in target_fields:
        kws = aliases[field]
        # 先精确匹配
        for h in clean_headers:
            if not h or h in used_cols:
                continue
            hl = h.lower()
            if any(hl == kw.lower() for kw in kws):
                mapping[field] = {"source_col": h, "confidence": "HIGH", "reason": "列名精确匹配"}
                used_cols.add(h)
                break
        if mapping[field]["source_col"]:
            continue
        # 再包含匹配（避免将「借方金额」误判给「amount」，优先给 debit_amount）
        if field == "amount":
            continue
        for h in clean_headers:
            if not h or h in used_cols:
                continue
            hl = h.lower()
            if any(kw.lower() in hl for kw in kws if len(kw) >= 2):
                mapping[field] = {"source_col": h, "confidence": "MEDIUM", "reason": "列名关键词匹配"}
                used_cols.add(h)
                break

    # Tier 2：样本值特征推断（仅补齐尚未匹配的日期/金额核心列）
    if sample_rows:
        date_field = "expense_date" if file_kind == "expense" else "tx_date"
        for c_idx, h in enumerate(clean_headers):
            if not h or h in used_cols:
                continue
            vals = [r[c_idx].strip() for r in sample_rows if c_idx < len(r) and r[c_idx].strip()]
            if len(vals) < 2:
                continue
            if not mapping[date_field]["source_col"]:
                dt_ratio = sum(1 for v in vals if normalize_date_str(v) is not None) / len(vals)
                if dt_ratio >= 0.70:
                    mapping[date_field] = {"source_col": h, "confidence": "MEDIUM", "reason": f"样本日期占比 {dt_ratio*100:.0f}%"}
                    used_cols.add(h)
                    continue
            if not mapping["amount"]["source_col"] and not mapping["debit_amount"]["source_col"]:
                amt_ratio = sum(1 for v in vals if normalize_amount_str(v) is not None) / len(vals)
                if amt_ratio >= 0.75:
                    mapping["amount"] = {"source_col": h, "confidence": "MEDIUM", "reason": f"样本数值占比 {amt_ratio*100:.0f}%"}
                    used_cols.add(h)

    return mapping


def _is_summary_row(row_vals: list[str]) -> tuple[bool, str]:
    non_empty = [c.strip() for c in row_vals if c.strip()]
    if not non_empty:
        return False, ""
    head_text = " ".join(non_empty[:3])
    for kw in _SUMMARY_KEYWORDS:
        if kw in head_text:
            return True, kw
    if _SUMMARY_COUNT_RE.search(" ".join(non_empty)):
        return True, "笔数统计行"
    return False, ""


def extract_mapped_rows_and_summaries(
    rows: list[list[str]],
    header_row_index: int,
    column_mapping: dict[str, str],
    file_kind: str = "expense",
) -> dict[str, Any]:
    """根据用户确认的字段映射提取明细行、剥离汇总行并计算表内合计核对结果（纯 Decimal）。"""
    if header_row_index < 0 or header_row_index >= len(rows):
        raise ValueError("表头行号超出范围")

    headers = [str(h or "").strip() for h in rows[header_row_index]]
    col_idx_map: dict[str, int] = {}
    for target_field, source_col in column_mapping.items():
        sc = str(source_col or "").strip()
        if sc and sc in headers:
            col_idx_map[target_field] = headers.index(sc)

    has_amount = "amount" in col_idx_map
    has_debit_credit = "debit_amount" in col_idx_map or "credit_amount" in col_idx_map
    if not has_amount and not has_debit_credit:
        raise ValueError("未识别到金额列（或借/贷方金额列），无法执行财务分析")

    def _cell(row_vals: list[str], field: str) -> str:
        idx = col_idx_map.get(field)
        if idx is None or idx >= len(row_vals):
            return ""
        return str(row_vals[idx] or "").strip()

    def _row_amount_str(row_vals: list[str]) -> str:
        if has_amount:
            norm = normalize_amount_str(_cell(row_vals, "amount"))
            if norm is not None:
                return norm
            return _cell(row_vals, "amount")
        d_raw = normalize_amount_str(_cell(row_vals, "debit_amount"))
        c_raw = normalize_amount_str(_cell(row_vals, "credit_amount"))
        if d_raw is None and c_raw is None:
            return ""
        d_val = Decimal(d_raw) if d_raw is not None else Decimal("0.00")
        c_val = Decimal(c_raw) if c_raw is not None else Decimal("0.00")
        return format((d_val - c_val).quantize(CENT_QUANT, rounding=ROUND_HALF_UP), "f")

    raw_records: list[tuple[int, dict[str, Any]]] = []
    summary_rows: list[dict[str, Any]] = []
    parsed_total = Decimal("0.00")
    source_total: Decimal | None = None
    best_source_priority = 0

    has_vid_col = "voucher_id" in col_idx_map
    has_date_col = "expense_date" in col_idx_map
    has_dept_col = "department" in col_idx_map
    last_vid = ""
    last_dt = ""

    for r_idx in range(header_row_index + 1, len(rows)):
        row_vals = rows[r_idx]
        if not any(str(c or "").strip() for c in row_vals):
            continue
        excel_row_no = r_idx + 1

        is_sum, label = _is_summary_row(row_vals)
        if is_sum:
            amt_str = _row_amount_str(row_vals)
            amt_dec: Decimal | None = None
            try:
                if amt_str:
                    amt_dec = Decimal(amt_str).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
            except InvalidOperation:
                amt_dec = None
            summary_rows.append(
                {
                    "row_number": excel_row_no,
                    "label": label,
                    "raw_text": " | ".join(c.strip() for c in row_vals if c.strip())[:120],
                    "amount": format(amt_dec, "f") if amt_dec is not None else "",
                }
            )
            prio = _summary_total_priority(label)
            if amt_dec is not None and prio >= 2 and prio >= best_source_priority:
                best_source_priority = prio
                source_total = amt_dec
            # 遇到月度/年度汇总行时重置向下继承状态，避免跨月误继承
            if prio >= 2:
                last_vid = ""
                last_dt = ""
            continue

        amt_str = _row_amount_str(row_vals)
        try:
            if amt_str:
                parsed_total += Decimal(amt_str).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            pass

        if file_kind == "expense":
            raw_vid = normalize_id_str(_cell(row_vals, "voucher_id"))
            dt_raw = _cell(row_vals, "expense_date")
            norm_dt = normalize_date_str(dt_raw)

            # 用友/金蝶序时账「未合并多行续行」向下继承：
            # 当凭证号列与日期列均已映射，且本行两者同时为空、具备有效金额、且上一行有合法凭证与日期时自动沿用
            if has_vid_col and has_date_col and not raw_vid and not dt_raw and last_vid and last_dt and amt_str:
                vid = last_vid
                dt_val = last_dt
            else:
                if has_vid_col:
                    # 凭证号列存在但仅凭证号缺失（有日期等）时保留空串交由 cleaner 隔离为脏行
                    vid = raw_vid
                else:
                    vid = raw_vid or f"ROW-{excel_row_no}"

                if has_date_col:
                    dt_val = norm_dt or dt_raw
                else:
                    dt_val = norm_dt or dt_raw or "1970-01-01"

                if raw_vid:
                    last_vid = raw_vid
                    if norm_dt:
                        last_dt = norm_dt

            dept = _cell(row_vals, "department") if has_dept_col else (_cell(row_vals, "department") or "未指定部门")
            cat = _cell(row_vals, "category") or "未分类"
            vendor = _cell(row_vals, "vendor") or "未注明往来单位"
            note = _cell(row_vals, "note")
            raw_records.append(
                (
                    excel_row_no,
                    {
                        "voucher_id": vid,
                        "expense_date": dt_val,
                        "department": dept,
                        "category": cat,
                        "vendor": vendor,
                        "amount": amt_str,
                        "note": note,
                    },
                )
            )
        else:
            btx = normalize_id_str(_cell(row_vals, "bank_tx_id")) or f"BNK-ROW-{excel_row_no}"
            dt_raw = _cell(row_vals, "tx_date")
            dt_val = normalize_date_str(dt_raw) or dt_raw
            party = _cell(row_vals, "counterparty") or "未注明往来单位"
            ref_v = normalize_id_str(_cell(row_vals, "ref_voucher_id"))
            memo = _cell(row_vals, "memo")
            raw_records.append(
                (
                    excel_row_no,
                    {
                        "bank_tx_id": btx,
                        "tx_date": dt_val,
                        "counterparty": party,
                        "amount": amt_str,
                        "ref_voucher_id": ref_v,
                        "memo": memo,
                    },
                )
            )

    diff_amount = (
        format((source_total - parsed_total).quantize(CENT_QUANT, rounding=ROUND_HALF_UP), "f")
        if source_total is not None
        else ""
    )

    # 计算启用与跳过的审计程序（缺列优雅降级说明）
    active_procedures: list[str] = []
    skipped_procedures: list[dict[str, str]] = []
    if file_kind == "expense":
        has_vendor = "vendor" in col_idx_map
        has_cat = "category" in col_idx_map
        has_note = "note" in col_idx_map
        has_date = "expense_date" in col_idx_map

        if has_vendor and has_date:
            active_procedures.append("重复入账与报销检查")
        else:
            skipped_procedures.append({"procedure": "重复入账与报销检查", "reason": "缺少往来单位或日期列"})

        if has_vendor and has_date:
            active_procedures.append("拆分规避审批检查")
        else:
            skipped_procedures.append({"procedure": "拆分规避审批检查", "reason": "缺少往来单位或日期列"})

        if has_cat:
            active_procedures.append("大额异常波动测试（按类别分组）")
        else:
            active_procedures.append("大额异常波动测试（全表合并分组）")

        if has_date:
            active_procedures.append("非工作日及截止期测试")
        else:
            skipped_procedures.append({"procedure": "非工作日及截止期测试", "reason": "缺少日期列"})

        if has_note:
            active_procedures.append("凭证摘要异常关键词检查")
        else:
            skipped_procedures.append({"procedure": "凭证摘要异常关键词检查", "reason": "缺少摘要/备注列"})

    return {
        "headers": headers,
        "raw_records": raw_records,
        "summary_rows": summary_rows,
        "table_reconciliation": {
            "source_total": format(source_total, "f") if source_total is not None else "",
            "parsed_total": format(parsed_total.quantize(CENT_QUANT, rounding=ROUND_HALF_UP), "f"),
            "diff_amount": diff_amount,
            "summary_row_count": len(summary_rows),
        },
        "active_procedures": active_procedures,
        "skipped_procedures": skipped_procedures,
    }
