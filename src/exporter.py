"""按部门严格数据隔离导出《审计问询单》模块（v4.3）。

核心原则：
1. 严格数据隔离：每个部门的 .xlsx 文件仅包含该部门自身的待核查/已确认疑点明细，绝不混入任何其他部门数据；
2. 财务与安全排版：抬头信息、冻结表头、金额 #,##0.00 格式、自动换行、横向适应一页宽、4 列浅底色业务反馈栏；
3. Excel 公式注入防御：任何文本值若以 = + - @ \t \r 开头，统一添加单引号安全前缀。
"""

from __future__ import annotations

import io
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

_RULE_DISPLAY: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复入账与报销", "高风险"),
    "keyword_red_flags": ("摘要异常关键词", "高风险"),
    "split_approvals": ("同日拆分规避审批", "中风险"),
    "split_approvals_window": ("跨日拆分规避审批", "中风险"),
    "near_threshold": ("卡线规避审批", "中风险"),
    "amount_outliers": ("大额异常波动", "中风险"),
    "timing_anomalies": ("非工作日及截止期异常", "中风险"),
}

_STATUS_DISPLAY: dict[str, str] = {
    "PENDING": "待复核",
    "CONFIRMED": "确认为发现",
    "FALSE_POSITIVE": "已排除",
}

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

_TITLE_FONT = Font(name="Microsoft YaHei", size=13, bold=True, color="0F172A")
_META_FONT = Font(name="Microsoft YaHei", size=10, color="475569")
_HEADER_FILL = PatternFill(start_color="0057FF", end_color="0057FF", fill_type="solid")
_FEEDBACK_HEADER_FILL = PatternFill(start_color="1E40AF", end_color="1E40AF", fill_type="solid")
_HEADER_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Microsoft YaHei", size=10, color="0F172A")
_FEEDBACK_CELL_FILL = PatternFill(start_color="F0F7FF", end_color="F0F7FF", fill_type="solid")
_THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)
_MONEY_FMT = "#,##0.00"


def sanitize_excel_text(val: Any) -> str:
    """防御 Excel 公式注入：文本若以 = + - @ \\t \\r 开头，强制添加安全前缀。"""
    text = str(val if val is not None else "")
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _to_dec(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    try:
        return Decimal(str(val).replace(",", "").strip()).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _extract_alert_vouchers(alert: dict[str, Any]) -> list[str]:
    details = alert.get("details") or {}
    if isinstance(details.get("voucher_ids"), list):
        return [str(v) for v in details["voucher_ids"] if v]
    if details.get("voucher_id"):
        return [str(details["voucher_id"])]
    return []


def _extract_alert_risk_label(alert: dict[str, Any]) -> str:
    details = alert.get("details") or {}
    if details.get("risk_level") in ("高风险", "中风险", "低风险"):
        return str(details["risk_level"])
    return _RULE_DISPLAY.get(str(alert.get("rule_name") or ""), ("例外事项", "中风险"))[1]


def _extract_alert_row_numbers(alert: dict[str, Any]) -> list[int]:
    details = alert.get("details") or {}
    out: list[int] = []
    if isinstance(details.get("row_numbers"), list):
        for r in details["row_numbers"]:
            try:
                out.append(int(r))
            except (TypeError, ValueError):
                pass
    elif details.get("row_number") is not None:
        try:
            out.append(int(details["row_number"]))
        except (TypeError, ValueError):
            pass
    return out


def _collect_rows_by_department(
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]],
    include_excluded: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """按部门严格聚合待问询分录行（支持一证多行分录不覆盖，同一分录多条告警合并关注点，绝不跨部门混入）。"""
    exp_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    exp_list_by_vid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in expenses:
        vid = str(e.get("voucher_id") or "").strip()
        if not vid:
            continue
        exp_list_by_vid[vid].append(e)
        if e.get("row_number") is not None:
            try:
                exp_by_key[(vid, int(e["row_number"]))] = e
            except (TypeError, ValueError):
                pass

    # 按 (department, (voucher_id, row_number)) 聚合：同一分录多条告警合并，同凭证不同分录各自保留
    grouped: dict[str, dict[tuple[str, int], dict[str, Any]]] = defaultdict(dict)

    for alert in alerts:
        status = str(alert.get("review_status") or "PENDING")
        if not include_excluded and status == "FALSE_POSITIVE":
            continue

        rule_name = str(alert.get("rule_name") or "")
        rule_label = _RULE_DISPLAY.get(rule_name, (rule_name or "例外事项", "中风险"))[0]
        risk_label = _extract_alert_risk_label(alert)
        summary_text = str(alert.get("summary") or "").strip()
        concern = f"[{rule_label}] {summary_text}" if summary_text else rule_label
        raw_vouchers = _extract_alert_vouchers(alert)
        raw_rows = _extract_alert_row_numbers(alert)
        details = alert.get("details") or {}

        # 将告警解析到对应的具体分录行列表
        resolved_entries: list[tuple[str, dict[str, Any] | None]] = []
        if raw_vouchers and raw_rows and len(raw_vouchers) == len(raw_rows):
            for vid, rn in zip(raw_vouchers, raw_rows):
                hit = exp_by_key.get((vid, rn))
                if hit is not None:
                    resolved_entries.append((vid, hit))
                elif exp_list_by_vid.get(vid):
                    for item in exp_list_by_vid[vid]:
                        resolved_entries.append((vid, item))
                else:
                    resolved_entries.append((vid, None))
        elif raw_vouchers and raw_rows:
            rset = set(raw_rows)
            for vid in dict.fromkeys(raw_vouchers):
                exact = [it for it in exp_list_by_vid.get(vid, ()) if int(it.get("row_number", -1)) in rset]
                if exact:
                    for item in exact:
                        resolved_entries.append((vid, item))
                elif exp_list_by_vid.get(vid):
                    for item in exp_list_by_vid[vid]:
                        resolved_entries.append((vid, item))
                else:
                    resolved_entries.append((vid, None))
        else:
            for vid in dict.fromkeys(raw_vouchers):
                if exp_list_by_vid.get(vid):
                    for item in exp_list_by_vid[vid]:
                        resolved_entries.append((vid, item))
                else:
                    resolved_entries.append((vid, None))

        for vid, exp in resolved_entries:
            if exp is not None:
                dept = str(exp.get("department") or "未分配部门").strip() or "未分配部门"
                row_num = int(exp.get("row_number", 0))
                exp_date = str(exp.get("expense_date") or "")
                category = str(exp.get("category") or "")
                vendor = str(exp.get("vendor") or "")
                amount = _to_dec(exp.get("amount", "0.00"))
                note = str(exp.get("note") or "")
            else:
                grp = details.get("group") if isinstance(details.get("group"), dict) else {}
                dept = str(details.get("department") or grp.get("department") or "未分配部门").strip() or "未分配部门"
                row_num = int(details.get("row_number") or 0)
                exp_date = str(details.get("expense_date") or grp.get("expense_date") or "")
                category = str(details.get("category") or "")
                vendor = str(details.get("vendor") or grp.get("vendor") or "")
                amount = _to_dec(details.get("amount", "0.00"))
                note = str(details.get("note") or "")

            entry_key = (vid, row_num)
            existing = grouped[dept].get(entry_key)
            if existing is None:
                grouped[dept][entry_key] = {
                    "voucher_id": vid,
                    "row_number": row_num,
                    "expense_date": exp_date,
                    "department": dept,
                    "category": category,
                    "vendor": vendor,
                    "amount": amount,
                    "note": note,
                    "concerns": [concern],
                    "risk_level": risk_label,
                    "review_status": status,
                }
            else:
                if concern not in existing["concerns"]:
                    existing["concerns"].append(concern)
                if risk_label == "高风险":
                    existing["risk_level"] = "高风险"
                if status == "CONFIRMED":
                    existing["review_status"] = "CONFIRMED"

    result: dict[str, list[dict[str, Any]]] = {}
    for dept, key_map in grouped.items():
        rows = list(key_map.values())
        rows.sort(key=lambda r: (0 if r["risk_level"] == "高风险" else 1, -r["amount"], r["row_number"]))
        result[dept] = rows
    return result


def get_inquiry_departments(
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]],
    include_excluded: bool = False,
) -> list[dict[str, Any]]:
    """汇总本批次涉及审计问询的各部门清单、待问询凭证数与去重金额。"""
    by_dept = _collect_rows_by_department(alerts, expenses, include_excluded=include_excluded)
    items: list[dict[str, Any]] = []
    for dept, rows in by_dept.items():
        total_amt = sum((r["amount"] for r in rows), start=Decimal("0.00")).quantize(Decimal("0.01"))
        items.append(
            {
                "department": dept,
                "voucher_count": len(rows),
                "total_amount": f"{total_amt:.2f}",
                "high_risk_count": sum(1 for r in rows if r["risk_level"] == "高风险"),
            }
        )
    items.sort(key=lambda x: (-_to_dec(x["total_amount"]), x["department"]))
    return items


def _display_width(text: Any) -> int:
    s = str(text or "")
    return sum(2 if ord(ch) > 127 else 1 for ch in s)


def _safe_filename_segment(name: str) -> str:
    cleaned = "".join(ch for ch in str(name or "未分配部门") if ch not in '\\/:*?"<>|\r\n\t')
    return cleaned.strip() or "未分配部门"


def build_department_inquiry_xlsx(
    batch_info: dict[str, Any],
    department: str,
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]],
    include_excluded: bool = False,
) -> bytes:
    """生成单个部门专属的《审计问询单 (.xlsx)》，严格隔离其他部门的全部数据。"""
    by_dept = _collect_rows_by_department(alerts, expenses, include_excluded=include_excluded)
    rows = by_dept.get(department, [])

    wb = Workbook()
    ws = wb.active
    ws.title = "审计问询单"

    batch_id = batch_info.get("id", "")
    gen_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    ws.merge_cells("A1:O1")
    ws["A1"] = sanitize_excel_text(f"内部审计问询单 —— {department}")
    ws["A1"].font = _TITLE_FONT
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells("A2:O2")
    ws["A2"] = sanitize_excel_text(
        f"审计批次：#{batch_id} ｜ 被问询部门：{department} ｜ 生成日期：{gen_date} ｜ 待核实凭证：{len(rows)} 笔"
    )
    ws["A2"].font = _META_FONT
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 20

    headers = [
        "序号",
        "凭证号",
        "原始行号",
        "发生日期",
        "费用类别",
        "往来单位",
        "金额（元）",
        "摘要",
        "审计关注点（程序及依据）",
        "风险等级",
        "当前复核状态",
        "业务部门情况说明",
        "佐证材料编号",
        "预计补充日期",
        "部门负责人确认",
    ]
    header_row = 4
    ws.row_dimensions[header_row].height = 26
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col_idx, value=text)
        cell.fill = _FEEDBACK_HEADER_FILL if col_idx >= 12 else _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _THIN_BORDER

    for idx, row in enumerate(rows, start=1):
        r_num = header_row + idx
        ws.row_dimensions[r_num].height = 28
        values = [
            idx,
            sanitize_excel_text(row["voucher_id"]),
            int(row["row_number"]),
            sanitize_excel_text(row["expense_date"]),
            sanitize_excel_text(row["category"]),
            sanitize_excel_text(row["vendor"]),
            float(row["amount"]),
            sanitize_excel_text(row["note"]),
            sanitize_excel_text("；".join(row["concerns"])),
            sanitize_excel_text(row["risk_level"]),
            sanitize_excel_text(_STATUS_DISPLAY.get(row["review_status"], row["review_status"])),
            "",
            "",
            "",
            "",
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=r_num, column=col_idx, value=val)
            cell.font = _BODY_FONT
            cell.border = _THIN_BORDER
            if col_idx == 7:
                cell.number_format = _MONEY_FMT
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in (1, 3, 4, 10, 11):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif col_idx >= 12:
                cell.fill = _FEEDBACK_CELL_FILL
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    ws.freeze_panes = f"A{header_row + 1}"

    fixed_widths = {
        1: 8,
        2: 16,
        3: 10,
        4: 13,
        5: 14,
        6: 22,
        7: 15,
        8: 26,
        9: 42,
        10: 11,
        11: 13,
        12: 28,
        13: 18,
        14: 16,
        15: 16,
    }
    for col_idx in range(1, len(headers) + 1):
        col_letter = get_column_letter(col_idx)
        max_w = fixed_widths.get(col_idx, 14)
        for r in range(header_row, header_row + len(rows) + 1):
            v = ws.cell(row=r, column=col_idx).value
            w = min(_display_width(v) + 4, 46)
            if w > max_w:
                max_w = w
        ws.column_dimensions[col_letter].width = max_w

    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_all_departments_inquiry_zip(
    batch_info: dict[str, Any],
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]],
    include_excluded: bool = False,
) -> bytes:
    """按涉险部门逐个生成严格隔离的独立 .xlsx 文件，并在内存中打包为 .zip 下载流。"""
    by_dept = _collect_rows_by_department(alerts, expenses, include_excluded=include_excluded)
    buf = io.BytesIO()
    batch_id = batch_info.get("id", "")
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for dept in sorted(by_dept.keys()):
            xlsx_bytes = build_department_inquiry_xlsx(
                batch_info=batch_info,
                department=dept,
                alerts=alerts,
                expenses=expenses,
                include_excluded=include_excluded,
            )
            safe_dept = _safe_filename_segment(dept)
            zf.writestr(f"审计问询单_批次{batch_id}_{safe_dept}.xlsx", xlsx_bytes)
    return buf.getvalue()
