"""多页签标准 Excel 审计底稿生成模块（v2.3）：使用 openpyxl + io.BytesIO 内存生成。

包含 4 个标准中文财务页签：
1. 审计结论汇总
2. 风险告警及复核明细
3. 银企对账差异明细
4. 各部门费用汇总
"""

from __future__ import annotations

import io
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.rule_registry import sanitize_excel_text

_RULE_META: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复报销", "高风险"),
    "amount_outliers": ("大额异常波动", "高风险"),
    "keyword_red_flags": ("摘要异常关键词", "高风险"),
    "split_approvals": ("同日拆分规避审批", "中风险"),
    "split_approvals_window": ("跨日拆单", "中风险"),
    "near_threshold": ("卡线规避审批", "中风险"),
    "timing_anomalies": ("非工作日及截止期异常", "中风险"),
}

_REVIEW_STATUS_LABELS: dict[str, str] = {
    "PENDING": "待复核",
    "CONFIRMED": "确认异常",  # 既有测试 test_v23_review_workpaper.py 断言该字符串
    "FALSE_POSITIVE": "排除疑点（合理事项）",
}

_RECON_STATUS_LABELS: dict[str, str] = {
    "MATCHED": "已勾稽",
    "AMOUNT_MISMATCH": "金额差异",
    "BOOK_ONLY": "有账无银",  # 既有测试 test_v23_review_workpaper.py 断言该字符串
    "BANK_ONLY": "有银无账",  # 既有测试 test_v23_review_workpaper.py 断言该字符串
}

_HEADER_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
_HEADER_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
_BODY_FONT = Font(name="Microsoft YaHei", size=10, color="0F172A")
_BOLD_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="0F172A")
_CONFIRMED_FILL = PatternFill(start_color="FFF1F2", end_color="FFF1F2", fill_type="solid")
_CONFIRMED_FONT = Font(name="Microsoft YaHei", size=10, bold=True, color="E11D48")
_FALSE_POS_FONT = Font(name="Microsoft YaHei", size=10, color="64748B")
_THIN_BORDER = Border(
    left=Side(style="thin", color="E2E8F0"),
    right=Side(style="thin", color="E2E8F0"),
    top=Side(style="thin", color="E2E8F0"),
    bottom=Side(style="thin", color="E2E8F0"),
)
_MONEY_FMT = "#,##0.00"
_PCT_FMT = "0.0%"


def _to_decimal(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val
    try:
        return Decimal(str(val))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _extract_vouchers_and_rows(alert: dict[str, Any]) -> tuple[list[str], list[int]]:
    details = alert.get("details") or {}
    vouchers: list[str] = []
    rows: list[int] = []

    if isinstance(details.get("voucher_ids"), list):
        vouchers.extend(str(v) for v in details["voucher_ids"] if v)
    elif details.get("voucher_id"):
        vouchers.append(str(details["voucher_id"]))

    if isinstance(details.get("row_numbers"), list):
        for r in details["row_numbers"]:
            try:
                rows.append(int(r))
            except (TypeError, ValueError):
                pass
    elif details.get("row_number") is not None:
        try:
            rows.append(int(details["row_number"]))
        except (TypeError, ValueError):
            pass

    return list(dict.fromkeys(vouchers)), sorted(set(rows))


def _compute_dedup_risk_amount(
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]] | None = None,
) -> Decimal:
    """按涉险明细行（凭证号+行号）去重计算涉险总金额，支持一证多行分录且全链路 Decimal 精确累加。"""
    exp_amt_by_key: dict[tuple[str, int], Decimal] = {}
    exp_rows_by_vid: dict[str, list[tuple[int, Decimal]]] = {}
    if expenses:
        for e in expenses:
            vid = str(e.get("voucher_id") or "").strip()
            if not vid:
                continue
            amt = _to_decimal(e.get("amount", "0.00"))
            try:
                rn = int(e.get("row_number", 0))
            except (TypeError, ValueError):
                rn = 0
            exp_amt_by_key[(vid, rn)] = amt
            exp_rows_by_vid.setdefault(vid, []).append((rn, amt))

    seen_row_keys: set[tuple[str, int]] = set()
    seen_vouchers: set[str] = set()
    total_risk = Decimal("0.00")

    for alert in alerts:
        details = alert.get("details") or {}
        raw_vouchers: list[str] = []
        if isinstance(details.get("voucher_ids"), list):
            raw_vouchers.extend(str(v).strip() for v in details["voucher_ids"] if v)
        elif details.get("voucher_id"):
            raw_vouchers.append(str(details["voucher_id"]).strip())

        raw_rows: list[int] = []
        if isinstance(details.get("row_numbers"), list):
            for r in details["row_numbers"]:
                try:
                    raw_rows.append(int(r))
                except (TypeError, ValueError):
                    pass
        elif details.get("row_number") is not None:
            try:
                raw_rows.append(int(details["row_number"]))
            except (TypeError, ValueError):
                pass

        vouchers = list(dict.fromkeys(raw_vouchers))

        if raw_vouchers and exp_rows_by_vid:
            matched_keys: list[tuple[str, int, Decimal]] = []
            if len(raw_vouchers) == len(raw_rows) and raw_rows:
                for vid, rn in zip(raw_vouchers, raw_rows):
                    if (vid, rn) in exp_amt_by_key:
                        matched_keys.append((vid, rn, exp_amt_by_key[(vid, rn)]))
                    else:
                        for er, eamt in exp_rows_by_vid.get(vid, ()):
                            matched_keys.append((vid, er, eamt))
            elif raw_rows:
                rset = set(raw_rows)
                for vid in vouchers:
                    exact = [(er, eamt) for er, eamt in exp_rows_by_vid.get(vid, ()) if er in rset]
                    for er, eamt in (exact if exact else exp_rows_by_vid.get(vid, ())):
                        matched_keys.append((vid, er, eamt))
            else:
                for vid in vouchers:
                    for er, eamt in exp_rows_by_vid.get(vid, ()):
                        matched_keys.append((vid, er, eamt))

            for vid, rn, amt in matched_keys:
                rkey = (vid, rn)
                if rkey in seen_row_keys:
                    continue
                seen_row_keys.add(rkey)
                seen_vouchers.add(vid)
                total_risk += amt
            continue

        # 无原始流水映射时，基于告警详情按凭证去重估算
        if vouchers:
            new_vouchers = [v for v in vouchers if v not in seen_vouchers]
            if not new_vouchers:
                continue
            seen_vouchers.update(new_vouchers)
            if "amount" in details and len(vouchers) == 1:
                total_risk += _to_decimal(details["amount"])
            elif "total_amount" in details:
                total_risk += _to_decimal(details["total_amount"])
            elif isinstance(details.get("fingerprint"), dict) and "amount" in details["fingerprint"]:
                total_risk += _to_decimal(details["fingerprint"]["amount"]) * Decimal(len(new_vouchers))

    return total_risk.quantize(Decimal("0.01"))


def _display_width(text: Any) -> int:
    s = str(text or "")
    width = 0
    for ch in s:
        width += 2 if ord(ch) > 127 else 1
    return width


def _style_sheet(ws, money_cols: set[int] | None = None, pct_cols: set[int] | None = None) -> None:
    """统一财务底稿排版：深色加粗表头、冻结首行、细边框、数字格式与自适应列宽。"""
    money_cols = money_cols or set()
    pct_cols = pct_cols or set()
    ws.freeze_panes = "A2"

    max_col = ws.max_column
    max_row = ws.max_row

    for col_idx in range(1, max_col + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = _THIN_BORDER

    ws.row_dimensions[1].height = 24

    for row_idx in range(2, max_row + 1):
        ws.row_dimensions[row_idx].height = 20
        for col_idx in range(1, max_col + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            if cell.font == Font():
                cell.font = _BODY_FONT
            cell.border = _THIN_BORDER
            if col_idx in money_cols and isinstance(cell.value, (int, float)):
                cell.number_format = _MONEY_FMT
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in pct_cols and isinstance(cell.value, (int, float)):
                cell.number_format = _PCT_FMT
                cell.alignment = Alignment(horizontal="right", vertical="center")
            else:
                cell.alignment = Alignment(vertical="center")

    for col_idx in range(1, max_col + 1):
        col_letter = get_column_letter(col_idx)
        max_w = 10
        for row_idx in range(1, max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            w = _display_width(val)
            if w > max_w:
                max_w = w
        ws.column_dimensions[col_letter].width = min(max_w + 4, 52)


def build_audit_workpaper_bytes(
    batch_info: dict[str, Any],
    departments: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    reconciliation: dict[str, Any] | None = None,
    expenses: list[dict[str, Any]] | None = None,
) -> bytes:
    """在内存中生成包含 4 个标准中文页签的 .xlsx 审计底稿二进制字节流。"""
    wb = Workbook()

    # ------------------------------------------------------------------
    # 页签 1：审计结论汇总
    # ------------------------------------------------------------------
    ws_summary = wb.active
    ws_summary.title = "审计结论汇总"
    ws_summary.append(["审计指标", "数值 / 结论", "编报说明"])

    total_rows = int(batch_info.get("total_rows", 0))
    clean_rows = int(batch_info.get("clean_rows", 0))
    dirty_rows = int(batch_info.get("dirty_rows", 0))
    clean_rate = (clean_rows / total_rows) if total_rows > 0 else 1.0

    legal_total = sum(
        (_to_decimal(d.get("total_amount", "0.00")) for d in departments),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))
    dedup_risk_total = _compute_dedup_risk_amount(alerts, expenses=expenses)

    pending_cnt = sum(1 for a in alerts if (a.get("review_status") or "PENDING") == "PENDING")
    confirmed_cnt = sum(1 for a in alerts if a.get("review_status") == "CONFIRMED")
    false_pos_cnt = sum(1 for a in alerts if a.get("review_status") == "FALSE_POSITIVE")

    summary_rows: list[tuple[str, Any, str, str | None]] = [
        ("审计批次号", f"#{batch_info.get('id', '')}", "被审计数据导入批次编号", None),
        ("来源文件", str(batch_info.get("source_file", "")), "原始导入费用明细表文件名", None),
        ("导入时间 (UTC)", str(batch_info.get("imported_at", "")), "批次导入时间戳", None),
        ("总扫描行数", total_rows, "含有效样本与数据校验剔除记录", None),
        ("有效样本笔数", clean_rows, "通过完整性校验并纳入审计测试样本", None),
        ("数据校验剔除笔数", dirty_rows, "金额缺失/负数/格式缺陷被剔除记录", None),
        ("数据有效率", round(clean_rate, 4), "有效样本笔数 / 总扫描行数", _PCT_FMT),
        ("审计总体金额（元）", float(legal_total), "依据有效明细账汇总", _MONEY_FMT),
        ("例外事项涉及金额（元）", float(dedup_risk_total), "按凭证号去重汇总，防止多程序重复计入", _MONEY_FMT),
        ("审计疑点总数", len(alerts), "全部已执行审计程序识别的疑点事项", None),
        ("待复核疑点数", pending_cnt, "复核状态 = PENDING", None),
        ("确认为审计发现数", confirmed_cnt, "复核状态 = CONFIRMED", None),
        ("排除疑点数", false_pos_cnt, "复核状态 = FALSE_POSITIVE", None),
    ]

    if reconciliation is None:
        summary_rows.append(("银企对账概况", "未执行银企对账", "尚未导入外部银行对账单核验", None))
    else:
        r_sum = reconciliation.get("summary", {})
        bank_total = _to_decimal(r_sum.get("bank_total", "0.00"))
        net_diff = _to_decimal(r_sum.get("net_diff", "0.00"))
        recon_desc = (
            f"银企勾稽率 {float(r_sum.get('match_rate', 0.0)):.1f}% ｜ "
            f"已勾稽 {int(r_sum.get('matched_count', 0))} 笔 ｜ "
            f"金额差异 {int(r_sum.get('mismatch_count', 0))} 项 ｜ "
            f"有账无银 {int(r_sum.get('book_only_count', 0))} 项 ｜ "
            f"有银无账 {int(r_sum.get('bank_only_count', 0))} 项"
        )
        summary_rows.append(("银行对账单实付总额（元）", float(bank_total), "外部银行对账单有效流水总额", _MONEY_FMT))
        summary_rows.append(("账银净差额（元）", float(net_diff), "账面发生总额 - 银行对账单实付总额", _MONEY_FMT))
        summary_rows.append(("银企对账概况", recon_desc, "银企余额试算：" + ("平衡" if r_sum.get("is_balanced") else "不平"), None))

    for label, val, desc, num_fmt in summary_rows:
        ws_summary.append([label, val, desc])
        row_idx = ws_summary.max_row
        ws_summary.cell(row=row_idx, column=1).font = _BOLD_FONT
        val_cell = ws_summary.cell(row=row_idx, column=2)
        val_cell.font = _BODY_FONT
        if num_fmt:
            val_cell.number_format = num_fmt

    _style_sheet(ws_summary)

    # ------------------------------------------------------------------
    # 页签 2：风险告警及复核明细
    # ------------------------------------------------------------------
    ws_alerts = wb.create_sheet(title="风险告警及复核明细")
    ws_alerts.append(
        [
            "告警ID",
            "规则名称",
            "风险等级",
            "涉及凭证号",
            "原始行号",
            "风险摘要",
            "复核状态",
            "复核人",
            "复核说明",
            "复核时间",
        ]
    )

    if not alerts:
        ws_alerts.append(["—", "无异常", "正常", "—", "—", "本批次未检出规则异常", "—", "", "", ""])
    else:
        for alert in alerts:
            rule_name = str(alert.get("rule_name", ""))
            rule_cn, sev_cn = _RULE_META.get(rule_name, (rule_name, "中风险"))
            vouchers, rows = _extract_vouchers_and_rows(alert)
            v_str = "、".join(vouchers) if vouchers else "—"
            r_str = "、".join(f"第{r}行" for r in rows) if rows else "—"
            status_code = str(alert.get("review_status") or "PENDING")
            status_cn = _REVIEW_STATUS_LABELS.get(status_code, status_code)

            ws_alerts.append(
                [
                    int(alert.get("id", 0)),
                    rule_cn,
                    sev_cn,
                    sanitize_excel_text(v_str),
                    r_str,
                    sanitize_excel_text(str(alert.get("summary", ""))),
                    status_cn,
                    sanitize_excel_text(str(alert.get("reviewer", ""))),
                    sanitize_excel_text(str(alert.get("review_comment", ""))),
                    str(alert.get("reviewed_at", "")),
                ]
            )
            cur_row = ws_alerts.max_row
            if status_code == "CONFIRMED":
                for col_i in range(1, 11):
                    c = ws_alerts.cell(row=cur_row, column=col_i)
                    c.fill = _CONFIRMED_FILL
                    c.font = _CONFIRMED_FONT if col_i in (2, 7) else _BODY_FONT
            elif status_code == "FALSE_POSITIVE":
                for col_i in range(1, 11):
                    ws_alerts.cell(row=cur_row, column=col_i).font = _FALSE_POS_FONT

    _style_sheet(ws_alerts)

    # ------------------------------------------------------------------
    # 页签 3：银企对账差异明细
    # ------------------------------------------------------------------
    ws_recon = wb.create_sheet(title="银企对账差异明细")
    ws_recon.append(
        [
            "对账状态",
            "凭证号",
            "银行流水号",
            "日期（账/银）",
            "往来单位",
            "账面金额（元）",
            "银行金额（元）",
            "差额（账-银）",
            "核对说明",
        ]
    )

    if reconciliation is None:
        ws_recon.append(["未执行", "—", "—", "—", "—", 0.0, 0.0, 0.0, "本批次尚未执行银企对账"])
    else:
        diff_items = [
            it
            for it in reconciliation.get("items", [])
            if str(it.get("match_status", "")) != "MATCHED"
        ]
        if not diff_items:
            ws_recon.append(["完全勾稽", "—", "—", "—", "—", 0.0, 0.0, 0.0, "本批次银企对账全部完全勾稽，无差异项"])
        else:
            for item in diff_items:
                st_code = str(item.get("match_status", ""))
                st_cn = _RECON_STATUS_LABELS.get(st_code, st_code)
                exp_dt = item.get("expense_date") or ""
                tx_dt = item.get("tx_date") or ""
                dt_str = f"{exp_dt} / {tx_dt}" if (exp_dt and tx_dt and exp_dt != tx_dt) else (exp_dt or tx_dt or "—")
                party = item.get("vendor") or item.get("counterparty") or "—"

                ws_recon.append(
                    [
                        st_cn,
                        sanitize_excel_text(item.get("voucher_id") or "—"),
                        sanitize_excel_text(item.get("bank_tx_id") or "—"),
                        dt_str,
                        sanitize_excel_text(party),
                        float(_to_decimal(item.get("book_amount", "0.00"))),
                        float(_to_decimal(item.get("bank_amount", "0.00"))),
                        float(_to_decimal(item.get("diff_amount", "0.00"))),
                        sanitize_excel_text(str(item.get("match_note", ""))),
                    ]
                )

    _style_sheet(ws_recon, money_cols={6, 7, 8})

    # ------------------------------------------------------------------
    # 页签 4：各部门费用汇总
    # ------------------------------------------------------------------
    ws_dept = wb.create_sheet(title="各部门费用汇总")
    ws_dept.append(["部门", "有效样本笔数", "报销总额（元）", "总额占比"])

    if not departments:
        ws_dept.append(["暂无数据", 0, 0.0, 0.0])
    else:
        for d in departments:
            dept_amt = _to_decimal(d.get("total_amount", "0.00"))
            share = float(dept_amt / legal_total) if legal_total > 0 else 0.0
            ws_dept.append(
                [
                    str(d.get("department", "")),
                    int(d.get("expense_count", 0)),
                    float(dept_amt),
                    round(share, 4),
                ]
            )

    _style_sheet(ws_dept, money_cols={3}, pct_cols={4})

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
