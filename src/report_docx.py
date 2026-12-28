"""正式 Word（.docx）专项内部审计报告导出模块（零落盘内存生成）。"""

from __future__ import annotations

import io
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

_FONT_CN = "Microsoft YaHei"
_COLOR_DARK = RGBColor(0x0F, 0x17, 0x2A)
_COLOR_MUTED = RGBColor(0x47, 0x55, 0x69)
_COLOR_ACCENT = RGBColor(0xE1, 0x1D, 0x48)
_HEADER_FILL = "1E293B"


def _fmt_yuan(value: Any) -> str:
    try:
        dec = Decimal(str(value).replace(",", "").strip()).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return f"¥{dec:,.2f}"
    except (InvalidOperation, TypeError, ValueError):
        return f"¥{value}"


def _set_run_font(
    run: Any,
    size_pt: float = 10.0,
    bold: bool = False,
    color: RGBColor = _COLOR_DARK,
) -> None:
    run.font.name = _FONT_CN
    run._element.rPr.rFonts.set(qn("w:eastAsia"), _FONT_CN)
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.font.color.rgb = color


def _shade_cell(cell: Any, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    tc_pr.append(shd)


def _format_header_row(row: Any, headers: list[str]) -> None:
    for idx, text in enumerate(headers):
        cell = row.cells[idx]
        _shade_cell(cell, _HEADER_FILL)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(3)
        r = p.add_run(text)
        _set_run_font(r, size_pt=9.5, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))


def _summarize_live_review(
    alert_ids: list[Any],
    live_review_summary: dict[str, str] | None,
    finding_id: str,
) -> str:
    if live_review_summary and finding_id in live_review_summary:
        return str(live_review_summary[finding_id])
    if alert_ids:
        return "待复核"
    return "—"


def build_audit_report_docx_bytes(report_payload: dict[str, Any]) -> bytes:
    """将已生成的专项内部审计报告数据纯内存渲染为商务 Word（.docx）字节流。"""
    doc = Document()
    for section in doc.sections:
        section.top_margin = Cm(2.0)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)

    batch_id = int(report_payload.get("batch_id") or 0)
    source_file = str(report_payload.get("source_file") or f"batch_{batch_id}")
    generated_at = str(report_payload.get("generated_at") or "").replace("T", " ")[:16]
    structured = report_payload.get("structured_report")
    report_markdown = str(report_payload.get("report_markdown") or "")
    live_review_summary = report_payload.get("live_review_summary")

    es = structured.get("executive_summary", {}) if isinstance(structured, dict) else {}
    year = generated_at[:4] if len(generated_at) >= 4 and generated_at[:4].isdigit() else "2026"
    report_no = str(es.get("report_no") or f"LG-IA-{year}-{batch_id:04d}")

    # 1. 居中主标题 + 报告编号
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.space_after = Pt(4)
    title_r = title_p.add_run("关于费用报销流水的专项内部审计报告")
    _set_run_font(title_r, size_pt=16, bold=True)

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_p.paragraph_format.space_after = Pt(12)
    sub_r = sub_p.add_run(f"报告编号：{report_no}")
    _set_run_font(sub_r, size_pt=9.5, color=_COLOR_MUTED)

    # 2. 报告元数据表格
    meta_tbl = doc.add_table(rows=3, cols=4)
    meta_tbl.style = "Table Grid"
    meta_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    overall_rating = str(es.get("overall_rating") or "—")
    total_score = es.get("total_score")
    rating_txt = f"{overall_rating}（{total_score} 分）" if total_score is not None else overall_rating

    meta_rows = [
        ("审计对象", source_file, "出具日期", generated_at or "—"),
        ("主送单位", "管理层 / 审计委员会", "内部控制综合评级", rating_txt),
        (
            "审计总体金额",
            _fmt_yuan(es.get("legal_total_amount", "0.00")) if es else "—",
            "例外事项涉及金额",
            _fmt_yuan(es.get("dedup_risk_amount", "0.00")) if es else "—",
        ),
    ]
    for r_idx, (k1, v1, k2, v2) in enumerate(meta_rows):
        row = meta_tbl.rows[r_idx]
        for c_idx, txt in enumerate((k1, v1, k2, v2)):
            cell = row.cells[c_idx]
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(3)
            is_key = c_idx in (0, 2)
            if is_key:
                _shade_cell(cell, "F1F5F9")
            r = p.add_run(str(txt))
            _set_run_font(r, size_pt=9.5, bold=is_key)

    doc.add_paragraph()

    # 若无结构化报告，优雅回退将 Markdown 分段写入
    if not isinstance(structured, dict) or not es:
        h = doc.add_paragraph()
        _set_run_font(h.add_run("一、审计报告正文"), size_pt=12, bold=True)
        for line in report_markdown.splitlines():
            clean_line = line.strip()
            if not clean_line:
                continue
            p = doc.add_paragraph()
            if clean_line.startswith("#"):
                txt = clean_line.lstrip("#").strip()
                _set_run_font(p.add_run(txt), size_pt=11, bold=True)
            else:
                _set_run_font(p.add_run(clean_line), size_pt=9.5)
    else:
        # 3. 一、管理层摘要
        h1 = doc.add_paragraph()
        _set_run_font(h1.add_run("一、管理层摘要"), size_pt=12, bold=True)
        p_ms = doc.add_paragraph()
        _set_run_font(p_ms.add_run(str(structured.get("management_summary") or "")), size_pt=10)

        # 4. 二、主要审计发现与 4C 分析
        h2 = doc.add_paragraph()
        h2.paragraph_format.space_before = Pt(8)
        _set_run_font(h2.add_run("二、主要审计发现与 4C 分析"), size_pt=12, bold=True)
        findings = structured.get("findings") or []
        if not findings:
            p_ok = doc.add_paragraph()
            _set_run_font(p_ok.add_run("本批次未检出规则异常。"), size_pt=10)
        else:
            for fd in findings:
                f_id = str(fd.get("finding_id") or "")
                f_title = str(fd.get("title") or "")
                f_rating = str(fd.get("rating") or "")
                f_score = fd.get("score", 0)
                f_amt = _fmt_yuan(fd.get("total_finding_amount", "0.00"))
                fp = doc.add_paragraph()
                fp.paragraph_format.space_before = Pt(6)
                r_head = fp.add_run(f"{f_id}｜{f_title}（{f_rating} · {f_score} 分 · {f_amt}）")
                _set_run_font(
                    r_head,
                    size_pt=10.5,
                    bold=True,
                    color=_COLOR_ACCENT if f_rating in ("High", "Critical") else _COLOR_DARK,
                )
                for label, key in (
                    ("控制领域：", "control_area"),
                    ("标准（Criteria）：", "criteria"),
                    ("成因（Cause）：", "cause"),
                    ("影响（Consequence）：", "effect"),
                    ("整改建议：", "recommendation"),
                ):
                    dp = doc.add_paragraph()
                    dp.paragraph_format.space_before = Pt(1)
                    dp.paragraph_format.space_after = Pt(2)
                    _set_run_font(dp.add_run(label), size_pt=9.5, bold=True)
                    _set_run_font(dp.add_run(str(fd.get(key) or "—")), size_pt=9.5)

                obs_rows = fd.get("observation_rows") or []
                if obs_rows:
                    ev_tbl = doc.add_table(rows=1 + min(len(obs_rows), 10), cols=4)
                    ev_tbl.style = "Table Grid"
                    _format_header_row(ev_tbl.rows[0], ["凭证号", "日期", "往来单位", "金额"])
                    for idx, obs in enumerate(obs_rows[:10], start=1):
                        row = ev_tbl.rows[idx]
                        raw_vids = obs.get("voucher_ids")
                        if isinstance(raw_vids, list) and any(str(v).strip() for v in raw_vids):
                            vid_txt = "、".join(str(v).strip() for v in raw_vids if str(v).strip())
                        else:
                            vid_txt = str(obs.get("voucher_id") or "—").strip() or "—"
                        vals = [
                            vid_txt,
                            str(obs.get("date") or obs.get("expense_date") or "—"),
                            str(obs.get("vendor") or "—"),
                            _fmt_yuan(obs.get("amount", "0.00")),
                        ]
                        for c_idx, val in enumerate(vals):
                            p = row.cells[c_idx].paragraphs[0]
                            p.paragraph_format.space_before = Pt(2)
                            p.paragraph_format.space_after = Pt(2)
                            _set_run_font(p.add_run(val), size_pt=8.5)

        # 5. 三、管理层整改行动计划表（含当前复核状态）
        action_plan = structured.get("action_plan") or []
        if action_plan:
            h3 = doc.add_paragraph()
            h3.paragraph_format.space_before = Pt(10)
            _set_run_font(h3.add_run("三、管理层整改行动计划"), size_pt=12, bold=True)
            ap_tbl = doc.add_table(rows=1 + len(action_plan), cols=6)
            ap_tbl.style = "Table Grid"
            _format_header_row(
                ap_tbl.rows[0],
                ["编号", "等级", "控制缺陷", "责任岗位", "完成时限", "当前复核状态"],
            )
            finding_map = {str(f.get("finding_id") or ""): f for f in findings}
            for idx, item in enumerate(action_plan, start=1):
                f_id = str(item.get("finding_id") or "")
                alert_ids = (finding_map.get(f_id) or {}).get("alert_ids") or []
                status_txt = _summarize_live_review(alert_ids, live_review_summary, f_id)
                row = ap_tbl.rows[idx]
                vals = [
                    f_id,
                    str(item.get("rating") or ""),
                    str(item.get("title") or ""),
                    str(item.get("owner") or ""),
                    str(item.get("due_date") or ""),
                    status_txt,
                ]
                for c_idx, val in enumerate(vals):
                    p = row.cells[c_idx].paragraphs[0]
                    p.paragraph_format.space_before = Pt(2)
                    p.paragraph_format.space_after = Pt(2)
                    _set_run_font(p.add_run(val), size_pt=9.0)

        # 6. 四、积极观察与审计范围及固有局限性声明
        h4 = doc.add_paragraph()
        h4.paragraph_format.space_before = Pt(10)
        _set_run_font(h4.add_run("四、积极观察与审计固有局限"), size_pt=12, bold=True)
        for obs in structured.get("positive_observations") or []:
            op = doc.add_paragraph()
            _set_run_font(op.add_run(f"• {obs}"), size_pt=9.5)
        lim_p = doc.add_paragraph()
        _set_run_font(lim_p.add_run("范围与局限性："), size_pt=9.5, bold=True)
        _set_run_font(lim_p.add_run(str(structured.get("scope_and_limitations") or "")), size_pt=9.5)

    # 7. 审核签字栏
    doc.add_paragraph()
    sig_p = doc.add_paragraph()
    _set_run_font(
        sig_p.add_run("主审人：_______________    复核经理：_______________    日期：_______________"),
        size_pt=9.5,
        color=_COLOR_MUTED,
    )

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
