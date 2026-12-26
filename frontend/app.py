"""LedgerGuard 内部审计作业工作台（极简纯白 SaaS + @st.fragment + @st.dialog + 按需导出底稿）。"""

from __future__ import annotations

import csv
import html
import io
import json
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from frontend.api_client import APIClientError, DEFAULT_API_URL, LedgerGuardAPIClient
from frontend.charts import (
    build_alert_rule_bar_chart,
    build_daily_trend_chart,
    build_department_bar_chart,
)
from frontend.demo_data import get_demo_bank_csv_bytes, get_demo_csv_bytes
from frontend.metrics import (
    build_voucher_investigation_queue,
    calculate_risk_exposure,
    group_consolidated_reconciliation,
    is_low_amount_denoised_candidate,
)
from frontend.styles import (
    get_custom_css,
    get_rule_meta,
    render_big4_executive_strip,
    render_big4_finding_card,
    render_consolidated_group_card,
    render_empty_state,
    render_grouped_evidence_list,
    render_kpi_card,
    render_memo_header,
    render_priority_risk_card,
)

BENCHMARK_SUMMARY_PATH = PROJECT_ROOT / "benchmarks" / "reports" / "v34_full_summary.json"

REVIEW_STATUS_LABELS: dict[str, str] = {
    "PENDING": "待复核",
    "CONFIRMED": "确认为审计发现",
    "FALSE_POSITIVE": "排除疑点（合理事项）",
}
LABEL_TO_REVIEW_STATUS: dict[str, str] = {v: k for k, v in REVIEW_STATUS_LABELS.items()}

RECON_STATUS_META: dict[str, tuple[str, str]] = {
    "MATCHED": ("已勾稽", "lg-badge-clean"),
    "AMOUNT_MISMATCH": ("金额差异", "lg-badge-high"),
    "BOOK_ONLY": ("企付银未付（有账无银）", "lg-badge-high"),
    "BANK_ONLY": ("银付企未付（有银无账）", "lg-badge-medium"),
}

st.set_page_config(
    page_title="LedgerGuard 账本守卫 · 内部审计作业工作台",
    page_icon="LG",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(get_custom_css(), unsafe_allow_html=True)


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "api_url": os.getenv("LEDGER_GUARD_API_URL", DEFAULT_API_URL),
        "batch_id": None,
        "source_mode": None,
        "upload_meta": {},
        "departments": [],
        "alerts": [],
        "dirty_records": [],
        "expenses": [],
        "ai_report": None,
        "reconciliation": None,
        "workpaper_bytes": None,
        "last_file_name": None,
        "last_file_bytes": None,
        "applied_params": None,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _apply_upload_result(
    upload_res: dict[str, Any],
    summary_res: dict[str, Any],
    expenses_res: dict[str, Any],
    filename: str,
    file_bytes: bytes,
    params_snapshot: dict[str, Any],
) -> None:
    st.session_state["batch_id"] = upload_res["batch_id"]
    st.session_state["source_mode"] = "upload"
    st.session_state["upload_meta"] = {
        "source_file": upload_res.get("source_file", filename),
        "total_rows": int(upload_res.get("total_rows", 0)),
        "clean_rows": int(upload_res.get("clean_rows", 0)),
        "dirty_rows": int(upload_res.get("dirty_rows", 0)),
        "alert_count": int(upload_res.get("alert_count", 0)),
    }
    st.session_state["departments"] = summary_res.get("departments", [])
    st.session_state["alerts"] = upload_res.get("alerts", [])
    st.session_state["dirty_records"] = upload_res.get("dirty_records", [])
    st.session_state["expenses"] = expenses_res.get("expenses", [])
    st.session_state["ai_report"] = None
    st.session_state["reconciliation"] = None
    st.session_state["workpaper_bytes"] = None
    st.session_state["last_file_name"] = filename
    st.session_state["last_file_bytes"] = file_bytes
    st.session_state["applied_params"] = params_snapshot


def _apply_history_result(
    batch_id: int,
    summary_res: dict[str, Any],
    alerts_res: dict[str, Any],
    expenses_res: dict[str, Any],
) -> None:
    departments = summary_res.get("departments", [])
    alerts = alerts_res.get("alerts", [])
    expenses = expenses_res.get("expenses", [])
    clean_total = len(expenses) or sum(int(d.get("expense_count", 0)) for d in departments)
    st.session_state["batch_id"] = batch_id
    st.session_state["source_mode"] = "history"
    st.session_state["upload_meta"] = {
        "source_file": f"历史批次 #{batch_id}",
        "total_rows": None,
        "clean_rows": clean_total,
        "dirty_rows": None,
        "alert_count": len(alerts),
    }
    st.session_state["departments"] = departments
    st.session_state["alerts"] = alerts
    st.session_state["dirty_records"] = []
    st.session_state["expenses"] = expenses
    st.session_state["ai_report"] = None
    st.session_state["reconciliation"] = None
    st.session_state["workpaper_bytes"] = None
    st.session_state["last_file_name"] = None
    st.session_state["last_file_bytes"] = None
    st.session_state["applied_params"] = None


def _run_audit_upload(
    client: LedgerGuardAPIClient,
    filename: str,
    file_bytes: bytes,
    params: dict[str, Any],
) -> None:
    upload_res = client.upload_audit_csv(
        filename,
        file_bytes,
        split_window_days=params["split_window_days"],
        materiality_threshold=str(params["materiality_threshold"]),
        enable_timing_rules=params["enable_timing_rules"],
        enable_keyword_rules=params["enable_keyword_rules"],
        enable_fuzzy_vendor=params["enable_v32_precision"],
        duplicate_date_tolerance=1 if params["enable_v32_precision"] else 0,
        outlier_method="log_iqr" if params["enable_v32_precision"] else "iqr",
        min_group_size=10 if params["enable_v32_precision"] else 4,
    )
    bid = upload_res["batch_id"]
    summary_res = client.get_batch_summary(bid)
    expenses_res = client.get_batch_expenses(bid)
    _apply_upload_result(upload_res, summary_res, expenses_res, filename, file_bytes, params)


def _dirty_records_to_csv_bytes(dirty_records: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["原始行号", "凭证号", "拦截原因"])
    for item in dirty_records:
        writer.writerow(
            [
                item.get("row_number", ""),
                item.get("voucher_id", ""),
                "；".join(str(r) for r in item.get("reasons", [])),
            ]
        )
    return buf.getvalue().encode("utf-8-sig")


def _format_human_ts(raw_ts: str) -> str:
    text = str(raw_ts or "").strip()
    if "T" in text:
        date_part, rest = text.split("T", 1)
        time_part = rest.split("+", 1)[0].split("Z", 1)[0][:5]
        return f"{date_part} {time_part}" if time_part else date_part
    return text


def _render_guardrail_banner(verification: dict[str, Any] | None) -> None:
    if not isinstance(verification, dict):
        return
    v_status = str(verification.get("status", "PASSED"))
    v_cnt = int(verification.get("checked_vouchers_count", 0))
    r_cnt = int(verification.get("checked_rows_count", 0))
    a_cnt = int(verification.get("checked_amounts_count", 0))
    stats_txt = f"已核对 {v_cnt} 个凭证号 · {r_cnt} 个行号 · {a_cnt} 处金额"

    if v_status == "PASSED":
        st.markdown(
            f'<div style="margin-bottom:0.75rem;padding:0.65rem 0.9rem;border-radius:8px;'
            f'background:#ECFDF5;border:1px solid #A7F3D0;color:#059669;font-size:0.84rem;font-weight:600;">'
            f'报告数据与审计底稿交叉核对一致 &nbsp;·&nbsp; <span style="font-weight:500;">{html.escape(stats_txt)}</span></div>',
            unsafe_allow_html=True,
        )
    elif v_status == "CORRECTED":
        st.markdown(
            f'<div style="margin-bottom:0.55rem;padding:0.65rem 0.9rem;border-radius:8px;'
            f'background:#FFFBEB;border:1px solid #FDE68A;color:#D97706;font-size:0.84rem;font-weight:600;">'
            f'交叉复核已自动修正初稿数据偏差 &nbsp;·&nbsp; <span style="font-weight:500;">{html.escape(stats_txt)}</span></div>',
            unsafe_allow_html=True,
        )
        init_issues = verification.get("initial_issues") or []
        if init_issues:
            with st.expander(f"查看初稿已修正的 {len(init_issues)} 项数据偏差详情", expanded=False):
                for iss in init_issues:
                    st.markdown(f"- {html.escape(str(iss))}")
    elif v_status == "FLAGGED":
        cur_issues = verification.get("issues") or []
        items_html = "".join(f"<li>{html.escape(str(iss))}</li>" for iss in cur_issues)
        st.markdown(
            f'<div style="margin-bottom:0.75rem;padding:0.75rem 0.95rem;border-radius:8px;'
            f'background:#FFF1F2;border:1px solid #FECDD3;color:#E11D48;font-size:0.84rem;">'
            f'<div style="font-weight:700;margin-bottom:0.35rem;">发现未在账本中核实的表述，请人工复核</div>'
            f'<ul style="margin:0;padding-left:1.2rem;line-height:1.55;">{items_html}</ul></div>',
            unsafe_allow_html=True,
        )


@st.dialog("审计程序验证基准", width="large")
def _show_benchmark_dialog() -> None:
    if not BENCHMARK_SUMMARY_PATH.exists():
        st.info("尚未找到离线评测报告文件 `benchmarks/reports/v34_full_summary.json`，请先运行 `python -m benchmarks.evaluate`。")
        return
    try:
        data = json.loads(BENCHMARK_SUMMARY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        st.error(f"读取评测报告失败：{exc}")
        return

    v20 = data.get("v20", {})
    v33 = data.get("v33", {})
    gr = data.get("v34_guardrail", {})

    c1, c2, c3 = st.columns(3)
    with c1:
        f20 = v20.get("overall_audit_metrics", {}).get("f1", 0.0) * 100
        f33 = v33.get("overall_audit_metrics", {}).get("f1", 0.0) * 100
        st.metric("单表审计 F1", f"{f33:.1f}%", f"+{f33 - f20:.1f}pp (vs v2.0 {f20:.1f}%)")
    with c2:
        r20 = v20.get("reconciliation_metrics", {}).get("f1", 0.0) * 100
        r33 = v33.get("reconciliation_metrics", {}).get("f1", 0.0) * 100
        st.metric("银企对账 F1", f"{r33:.1f}%", f"+{r33 - r20:.1f}pp (vs v2.0 {r20:.1f}%)")
    with c3:
        rate = gr.get("interception_rate", 0.0) * 100
        st.metric("异常表述拦截率", f"{rate:.0f}%", f"{gr.get('adversarial_blocked', 0)}/{gr.get('adversarial_total', 0)} 测试样本")

    rows = [
        ("单表审计总体（凭证级）", v20.get("overall_audit_metrics", {}), v33.get("overall_audit_metrics", {})),
        ("程序 1：重复报销", v20.get("rule_metrics", {}).get("duplicate_claims", {}), v33.get("rule_metrics", {}).get("duplicate_claims", {})),
        ("程序 2：同日/跨日拆分审批", v20.get("rule_metrics", {}).get("split_approvals", {}), v33.get("rule_metrics", {}).get("split_approvals", {})),
        ("程序 3：大额异常波动（log_iqr）", v20.get("rule_metrics", {}).get("amount_outliers", {}), v33.get("rule_metrics", {}).get("amount_outliers", {})),
        ("银企对账差异检测", v20.get("reconciliation_metrics", {}), v33.get("reconciliation_metrics", {})),
    ]
    tbl = [
        {
            "评测维度": label,
            "v2.0 Precision": f"{m20.get('precision', 0)*100:.1f}%",
            "v3.x Precision": f"{m33.get('precision', 0)*100:.1f}%",
            "v2.0 Recall": f"{m20.get('recall', 0)*100:.1f}%",
            "v3.x Recall": f"{m33.get('recall', 0)*100:.1f}%",
            "v2.0 F1": f"{m20.get('f1', 0)*100:.1f}%",
            "v3.x F1": f"{m33.get('f1', 0)*100:.1f}%",
        }
        for label, m20, m33 in rows
    ]
    st.dataframe(pd.DataFrame(tbl), width="stretch", hide_index=True)
    st.caption(
        f"评测集：seed={v33.get('seed', 42)} · 报销 {v33.get('dataset_stats', {}).get('total_expenses', 0)} 笔 · "
        f"银行 {v33.get('dataset_stats', {}).get('total_bank_txs', 0)} 笔 · "
        f"交叉复核误判 {gr.get('benign_false_blocks', 0)}/{gr.get('benign_total', 0)}（耗时 {gr.get('elapsed_ms', 0)} ms）"
    )


@st.dialog("专项内部审计报告预览", width="large")
def _show_ai_report_dialog(report: dict[str, Any], batch_id: int) -> None:
    model_name = str(report.get("model", "unknown"))
    gen_time = _format_human_ts(str(report.get("generated_at", "")))
    source_file = str(report.get("source_file", f"batch_{batch_id}.csv"))
    verification = report.get("verification")
    with st.container(border=True):
        st.markdown(
            render_memo_header(
                batch_id=batch_id,
                source_file=source_file,
                model_name=model_name,
                human_ts=gen_time,
                verification=verification,
            ),
            unsafe_allow_html=True,
        )
        _render_guardrail_issues_only(verification)
        st.markdown(str(report.get("report_markdown", "")))
        st.markdown(
            '<div class="lg-memo-footer">附件：右侧支持性审计证据索引 · 标准四页签 Excel 审计工作底稿</div>',
            unsafe_allow_html=True,
        )
    st.download_button(
        label="下载报告 (.md) ↑",
        data=str(report.get("report_markdown", "")).encode("utf-8"),
        file_name=f"ledgerguard_report_batch_{batch_id}.md",
        mime="text/markdown",
    )


def _render_guardrail_issues_only(verification: dict[str, Any] | None) -> None:
    """紧贴公文页眉下方展示轻巧折叠的拦截明细（PASSED 时不占位）。"""
    if not isinstance(verification, dict):
        return
    v_status = str(verification.get("status", "PASSED"))
    if v_status == "CORRECTED":
        init_issues = verification.get("initial_issues") or []
        if init_issues:
            with st.expander(f"查看初稿被拦截并已纠偏的 {len(init_issues)} 项表述", expanded=False):
                for iss in init_issues:
                    st.markdown(f"- {html.escape(str(iss))}")
    elif v_status == "FLAGGED":
        cur_issues = verification.get("issues") or []
        if cur_issues:
            with st.expander(f"查看需人工复核的 {len(cur_issues)} 项未核实表述", expanded=True):
                for iss in cur_issues:
                    st.markdown(f"- {html.escape(str(iss))}")


@st.fragment
def _render_investigation_workbench(
    client: LedgerGuardAPIClient,
    batch_id: int,
    backend_online: bool,
    source_mode: str,
    selected_depts: list[str],
    all_depts: list[str],
) -> None:
    """Tab 2 邮箱式左右分屏 360° 原地核查工作台（局部刷新，绝不跳回顶部）。"""
    alerts_now: list[dict[str, Any]] = st.session_state["alerts"]
    expenses_now: list[dict[str, Any]] = st.session_state["expenses"]
    recon_now: dict[str, Any] | None = st.session_state["reconciliation"]
    dirty_now: list[dict[str, Any]] = st.session_state["dirty_records"]

    metrics_local = calculate_risk_exposure(
        expenses=expenses_now,
        alerts=alerts_now,
        selected_departments=selected_depts if all_depts else None,
    )
    rel_alerts = metrics_local["relevant_alerts"]
    queue_all = build_voucher_investigation_queue(
        expenses=expenses_now,
        alerts=rel_alerts,
        reconciliation=recon_now,
    )

    # 顶部复核进度条
    total_al = len(rel_alerts)
    confirmed_cnt = sum(1 for a in rel_alerts if a.get("review_status") == "CONFIRMED")
    false_pos_cnt = sum(1 for a in rel_alerts if a.get("review_status") == "FALSE_POSITIVE")
    pending_cnt = total_al - confirmed_cnt - false_pos_cnt
    reviewed_cnt = confirmed_cnt + false_pos_cnt
    ratio = (reviewed_cnt / total_al) if total_al > 0 else 1.0

    st.markdown(
        f'<div class="lg-widget-head" style="margin-top:0.25rem;margin-bottom:0.2rem;">'
        f'<span class="lg-widget-title">审计复核进度（{reviewed_cnt} / {total_al}）</span></div>',
        unsafe_allow_html=True,
    )
    st.progress(ratio)

    # 紧凑筛选栏（st.pills 快捷胶囊 + 规则筛选 + 关键词搜索）
    p_col, r_col, k_col = st.columns([1.8, 1.0, 1.2], gap="medium")
    with p_col:
        pill_choice = st.pills(
            "快捷状态筛选",
            options=["全部", "待复核", "高风险", "确认为审计发现", "排除疑点（合理事项）"],
            default="全部",
            label_visibility="collapsed",
            key="inv_status_pill",
        )
    rule_options = ["全部程序"] + sorted(
        {get_rule_meta(str(a.get("rule_name", "")))[0] for a in rel_alerts}
    )
    with r_col:
        sel_rule = st.selectbox(
            "审计程序筛选",
            options=rule_options,
            label_visibility="collapsed",
            key="inv_rule_filter",
        )
    with k_col:
        kw = st.text_input(
            "搜索凭证",
            placeholder="搜索凭证号 / 往来单位 / 摘要",
            label_visibility="collapsed",
            key="inv_kw_filter",
        ).strip()

    filtered_queue: list[dict[str, Any]] = []
    for item in queue_all:
        if pill_choice == "待复核" and item["review_status"] != "PENDING":
            continue
        if pill_choice == "高风险" and item["risk_level"] not in ("CRITICAL", "HIGH"):
            continue
        if pill_choice == "确认为审计发现" and item["review_status"] != "CONFIRMED":
            continue
        if pill_choice == "排除疑点（合理事项）" and item["review_status"] != "FALSE_POSITIVE":
            continue
        if sel_rule != "全部程序" and sel_rule not in item["rule_labels"]:
            continue
        if kw:
            hay = f"{item['voucher_id']} {item['vendor']} {item['department']} {item['note']}".lower()
            if kw.lower() not in hay:
                continue
        filtered_queue.append(item)

    if not filtered_queue:
        st.success("当前筛选条件下没有涉险凭证。")
    else:
        left_col, right_col = st.columns([1.05, 1.35], gap="large")
        with left_col:
            st.caption(f"涉险凭证队列：{len(filtered_queue)} 张（按 0–100 综合风险分降序）")
            q_rows = [
                {
                    "风险分": item["risk_score"],
                    "等级": item["risk_level_label"],
                    "凭证号": item["voucher_id"],
                    "金额": f"¥{item['amount']:,.2f}",
                    "规则数": item["rule_count"],
                    "复核状态": REVIEW_STATUS_LABELS.get(item["review_status"], "待复核"),
                }
                for item in filtered_queue
            ]
            event = st.dataframe(
                pd.DataFrame(q_rows),
                width="stretch",
                hide_index=True,
                height=540,
                on_select="rerun",
                selection_mode="single-row",
                key="inv_queue_table",
                column_config={
                    "风险分": st.column_config.NumberColumn("风险分", format="%d 分", width="small"),
                    "规则数": st.column_config.NumberColumn("规则数", format="%d", width="small"),
                },
            )
            sel_rows = event.selection.rows if event and getattr(event, "selection", None) else []
            selected_idx = sel_rows[0] if (sel_rows and sel_rows[0] < len(filtered_queue)) else 0
            current = filtered_queue[selected_idx]

        with right_col:
            with st.container(border=True):
                # 1. 凭证头信息
                lvl = current["risk_level"]
                lvl_cls = "lg-badge-high" if lvl == "CRITICAL" else ("lg-badge-medium" if lvl == "HIGH" else "lg-badge-denoised")
                st.markdown(
                    f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:0.75rem;flex-wrap:wrap;margin-bottom:0.35rem;">'
                    f'<div style="display:flex;align-items:center;gap:0.55rem;">'
                    f'<span style="font-size:1.3rem;font-weight:800;color:#0F172A;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;">'
                    f'{html.escape(current["voucher_id"])}</span>'
                    f'<span class="lg-badge {lvl_cls}">{current["risk_score"]}分 · {html.escape(current["risk_level_label"])}</span>'
                    f"</div>"
                    f'<span style="font-size:1.3rem;font-weight:800;color:#0F172A;font-variant-numeric:tabular-nums;">¥{current["amount"]:,.2f}</span>'
                    f"</div>"
                    f'<div style="font-size:0.82rem;color:#64748B;margin-bottom:0.65rem;">'
                    f'{html.escape(current["expense_date"])} · {html.escape(current["department"])} · '
                    f'{html.escape(current["category"])} · {html.escape(current["vendor"])} · 第 {html.escape(str(current["row_number"]))} 行'
                    f'</div>',
                    unsafe_allow_html=True,
                )
                if current["note"]:
                    st.caption(f"摘要备注：{current['note']}")

                st.divider()

                # 2. 白盒算法证据区
                st.markdown("**白盒算法证据**")
                if current["explain_tags"]:
                    pills_html = "".join(
                        f'<span class="lg-explain-pill">{html.escape(tag)}</span>'
                        for tag in current["explain_tags"]
                    )
                    st.markdown(f'<div style="margin-bottom:0.45rem;">{pills_html}</div>', unsafe_allow_html=True)

                for al in current["alerts"]:
                    r_label, r_sev = get_rule_meta(str(al.get("rule_name", "")))
                    r_col_hex = "#E11D48" if r_sev == "high" else "#D97706"
                    rev_lbl = REVIEW_STATUS_LABELS.get(str(al.get("review_status") or "PENDING"), "待复核")
                    rev_ts = _format_human_ts(str(al.get("reviewed_at") or ""))
                    rev_extra = f" · {html.escape(str(al.get('reviewer') or ''))}" if al.get("reviewer") else ""
                    rev_ts_txt = f" · {html.escape(rev_ts)}" if rev_ts else ""
                    st.markdown(
                        f'<div style="padding:0.5rem 0;border-bottom:1px solid #F1F5F9;">'
                        f'<div style="font-size:0.86rem;color:#0F172A;font-weight:700;">'
                        f'{html.escape(r_label)} <span style="color:{r_col_hex};font-weight:600;font-size:0.78rem;">· {html.escape(rev_lbl)}{rev_extra}{rev_ts_txt}</span></div>'
                        f'<div style="font-size:0.84rem;color:#334155;margin-top:0.15rem;">{html.escape(str(al.get("summary", "")))}</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                with st.expander("查看程序测试底稿数据", expanded=False):
                    st.json([a.get("details", {}) for a in current["alerts"]])

                # 3. 银企对账联动状态卡
                st.markdown("<div style='height:0.35rem;'></div>", unsafe_allow_html=True)
                st.markdown("**银企对账联动**")
                recon_item = current.get("recon_item")
                if recon_now is None:
                    st.caption("尚未执行银企对账，可前往「银企对账核验」页签交叉印证。")
                elif recon_item is None:
                    st.caption("该凭证暂未出现在当前批次的银企对账结果中。")
                else:
                    rc_code = str(recon_item.get("match_status", ""))
                    rc_label, rc_cls = RECON_STATUS_META.get(rc_code, (rc_code, "lg-badge-denoised"))
                    btx = html.escape(str(recon_item.get("bank_tx_id") or "—"))
                    note = html.escape(str(recon_item.get("match_note") or ""))
                    st.markdown(
                        f'<div style="padding:0.55rem 0.75rem;border-radius:8px;background:#FAFBFD;border:1px solid #E5E7EB;font-size:0.82rem;">'
                        f'<span class="lg-badge {rc_cls}">{html.escape(rc_label)}</span> '
                        f'<span style="color:#475569;margin-left:0.4rem;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;">银行流水：{btx}</span>'
                        f'<div style="color:#475569;margin-top:0.25rem;">{note}</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                st.divider()

                # 4. 审计复核记录
                st.markdown("**审计复核记录**")
                v_alerts = current["alerts"]
                vid_key = current["voucher_id"]
                target_alert = v_alerts[0]
                apply_all = False

                if len(v_alerts) > 1:
                    al_labels = [
                        f"#{a.get('id')} {get_rule_meta(str(a.get('rule_name', '')))[0]}"
                        for a in v_alerts
                    ]
                    sel_al_idx = st.selectbox(
                        "选择要复核的疑点",
                        options=range(len(v_alerts)),
                        format_func=lambda i: al_labels[i],
                        key=f"inv_target_al_{vid_key}",
                    )
                    target_alert = v_alerts[sel_al_idx]
                    apply_all = st.checkbox(
                        f"同步应用到该凭证全部 {len(v_alerts)} 项疑点",
                        value=True,
                        key=f"inv_apply_all_{vid_key}",
                    )

                cur_st = str(target_alert.get("review_status") or "PENDING")
                st_choices = ["确认为审计发现", "排除疑点（合理事项）", "待复核"]
                default_idx = st_choices.index(REVIEW_STATUS_LABELS.get(cur_st, "待复核"))

                with st.form(key=f"inv_review_form_{vid_key}_{target_alert.get('id')}"):
                    fc1, fc2 = st.columns([1, 1])
                    with fc1:
                        new_lbl = st.selectbox("复核结论", options=st_choices, index=default_idx)
                    with fc2:
                        new_reviewer = st.text_input(
                            "复核人",
                            value=str(target_alert.get("reviewer") or ""),
                            placeholder="例如：王审计",
                        )
                    new_comment = st.text_input(
                        "核查依据与说明",
                        value=str(target_alert.get("review_comment") or ""),
                        placeholder="例如：已核对原始发票与审批记录",
                    )
                    saved_btn = st.form_submit_button(
                        "保存复核记录",
                        type="primary",
                        disabled=not backend_online,
                    )
                    if saved_btn:
                        targets = v_alerts if apply_all else [target_alert]
                        new_code = LABEL_TO_REVIEW_STATUS[new_lbl]
                        updated_map: dict[int, dict[str, Any]] = {}
                        try:
                            for t_al in targets:
                                t_id = int(t_al["id"])
                                updated_map[t_id] = client.update_alert_review(
                                    alert_id=t_id,
                                    review_status=new_code,
                                    reviewer=new_reviewer.strip(),
                                    review_comment=new_comment.strip(),
                                )
                            st.session_state["alerts"] = [
                                updated_map.get(int(a.get("id", -1)), a)
                                for a in st.session_state["alerts"]
                            ]
                            st.session_state["workpaper_bytes"] = None
                            st.toast("复核结果已保存")
                            st.rerun(scope="fragment")
                        except APIClientError as exc:
                            st.error(exc.message)

    # 底部保留数据完整性校验剔除清单
    st.divider()
    d_head, d_btn = st.columns([3.2, 1.1])
    with d_head:
        st.markdown(
            f'<div class="lg-widget-title">数据完整性校验剔除清单（{len(dirty_now)} 条）</div>',
            unsafe_allow_html=True,
        )
    if source_mode == "history":
        st.info("当前为历史审计批次追溯模式，不包含本次导入时的数据校验剔除明细。")
    elif not dirty_now:
        st.success("本批次所有记录均通过数据完整性校验，无记录被剔除。")
    else:
        with d_btn:
            st.download_button(
                label="导出剔除数据清单 (.csv)",
                data=_dirty_records_to_csv_bytes(dirty_now),
                file_name=f"excluded_records_batch_{batch_id}.csv",
                mime="text/csv",
                width="stretch",
            )
        dirty_df = pd.DataFrame(
            [
                {
                    "原始行号": item.get("row_number"),
                    "凭证号": item.get("voucher_id"),
                    "拦截原因": "；".join(str(r) for r in item.get("reasons", [])),
                }
                for item in dirty_now
            ]
        )
        st.dataframe(dirty_df, width="stretch", hide_index=True)


_init_session_state()

# ==============================================================================
# 左侧控制栏（编号清晰连续：1.数据接入 2.审计规则与重要性参数 3.部门筛选）
# ==============================================================================
with st.sidebar:
    st.markdown(
        """
        <div class="lg-brand">
            <span class="lg-brand-mark">LG</span>
            <div>
                <div class="lg-brand-name">LedgerGuard</div>
                <div class="lg-brand-sub">内部审计作业工作台</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    api_url_input = st.text_input(
        "后端服务地址",
        value=st.session_state["api_url"],
        label_visibility="collapsed",
        help="FastAPI 后端服务地址",
    ).strip()
    st.session_state["api_url"] = api_url_input or DEFAULT_API_URL
    client = LedgerGuardAPIClient(base_url=st.session_state["api_url"])

    try:
        health = client.check_health()
        version = html.escape(str(health.get("version", "unknown")))
        st.markdown(
            f'<div style="margin-bottom:0.65rem;"><span class="lg-badge lg-badge-clean">● 后端在线 · v{version}</span></div>',
            unsafe_allow_html=True,
        )
        backend_online = True
    except APIClientError:
        st.markdown(
            '<div style="margin-bottom:0.4rem;"><span class="lg-badge lg-badge-high">● 后端离线</span></div>',
            unsafe_allow_html=True,
        )
        st.caption("请先启动：`uvicorn src.api:app --reload`")
        backend_online = False

    st.divider()
    st.markdown("**1. 被审计数据导入**")
    uploaded_file = st.file_uploader(
        "上传费用明细表（.csv）",
        type=["csv"],
        label_visibility="collapsed",
    )

    st.markdown("**2. 审计程序与重要性水平**")
    with st.expander("展开设定程序参数", expanded=False):
        split_window_days = st.slider(
            "拆分审批核查期间（日）",
            min_value=1,
            max_value=7,
            value=3,
            help="1 日为同日拆分审批；3 日为连续 3 日内跨日拆分审批",
        )
        materiality_threshold = st.number_input(
            "实际执行的重要性（元）",
            min_value=0,
            max_value=100000,
            value=500,
            step=100,
            help="低于实际执行的重要性水平的零星波动与非工作日小额事项不作为重点审计疑点",
        )
        enable_timing_rules = st.checkbox("非工作日及截止期测试", value=True)
        enable_keyword_rules = st.checkbox("凭证摘要异常关键词检查", value=True)
        enable_v32_precision = st.checkbox(
            "启用往来单位名称归并及稳健统计测试",
            value=True,
            help="自动归并相似往来单位简称，并对右偏金额采用对数四分位距与小样本保护",
        )

    current_params = {
        "split_window_days": int(split_window_days),
        "materiality_threshold": int(materiality_threshold),
        "enable_timing_rules": bool(enable_timing_rules),
        "enable_keyword_rules": bool(enable_keyword_rules),
        "enable_v32_precision": bool(enable_v32_precision),
    }
    params_dirty = (
        st.session_state["applied_params"] is not None
        and st.session_state["applied_params"] != current_params
        and st.session_state["last_file_bytes"] is not None
    )

    if st.button("执行审计程序", type="primary", width="stretch", disabled=not backend_online):
        if uploaded_file is None:
            st.warning("请先上传费用明细表（.csv），或点击下方「载入样本数据」。")
        else:
            try:
                with st.spinner("正在执行数据校验、审计程序与结果归档..."):
                    _run_audit_upload(client, uploaded_file.name, uploaded_file.getvalue(), current_params)
            except APIClientError as exc:
                st.error(exc.message)

    if st.button("载入样本数据", type="secondary", width="stretch", disabled=not backend_online):
        try:
            demo_name, demo_bytes = get_demo_csv_bytes()
            with st.spinner("正在按当前参数对样本数据执行审计程序..."):
                _run_audit_upload(client, demo_name, demo_bytes, current_params)
        except APIClientError as exc:
            st.error(exc.message)

    if params_dirty:
        if st.button("按新参数重新执行审计", type="primary", width="stretch", disabled=not backend_online):
            try:
                with st.spinner("正在按新参数重新执行审计程序..."):
                    _run_audit_upload(
                        client,
                        st.session_state["last_file_name"],
                        st.session_state["last_file_bytes"],
                        current_params,
                    )
            except APIClientError as exc:
                st.error(exc.message)

    with st.expander("调阅历史审计批次", expanded=False):
        history_batch_id = st.number_input("审计批次号", min_value=1, step=1, value=1)
        if st.button("调阅历史审计批次", type="secondary", width="stretch", disabled=not backend_online):
            try:
                with st.spinner(f"正在查询批次 #{int(history_batch_id)}..."):
                    summary_res = client.get_batch_summary(int(history_batch_id))
                    alerts_res = client.get_batch_alerts(int(history_batch_id))
                    expenses_res = client.get_batch_expenses(int(history_batch_id))
                    _apply_history_result(int(history_batch_id), summary_res, alerts_res, expenses_res)
            except APIClientError as exc:
                st.error(exc.message)

    all_depts = [
        str(d.get("department", ""))
        for d in st.session_state["departments"]
        if d.get("department")
    ]
    selected_depts: list[str] = all_depts
    if all_depts:
        st.divider()
        st.markdown("**3. 审计范围筛选（部门）**")
        selected_depts = st.multiselect(
            "选择要查看的部门",
            options=all_depts,
            default=all_depts,
            label_visibility="collapsed",
        )

# ==============================================================================
# 主工作区
# ==============================================================================
if st.session_state["batch_id"] is None:
    st.markdown(render_empty_state(), unsafe_allow_html=True)
    st.stop()

batch_id: int = st.session_state["batch_id"]
source_mode: str = st.session_state["source_mode"] or "upload"
meta: dict[str, Any] = st.session_state["upload_meta"]
alerts_all: list[dict[str, Any]] = st.session_state["alerts"]
expenses_all: list[dict[str, Any]] = st.session_state["expenses"]

if not expenses_all and backend_online:
    try:
        expenses_all = client.get_batch_expenses(batch_id).get("expenses", [])
        st.session_state["expenses"] = expenses_all
    except APIClientError:
        expenses_all = []

metrics = calculate_risk_exposure(
    expenses=expenses_all,
    alerts=alerts_all,
    selected_departments=selected_depts if all_depts else None,
)
dept_breakdown: list[dict[str, Any]] = metrics["department_breakdown"]
relevant_alerts: list[dict[str, Any]] = metrics["relevant_alerts"]
flagged_rules_by_key: dict[str, list[tuple[str, str, str]]] = metrics["flagged_rules_by_key"]
investigation_queue = build_voucher_investigation_queue(
    expenses=expenses_all,
    alerts=relevant_alerts,
    reconciliation=st.session_state["reconciliation"],
)

total_rows = meta.get("total_rows")
clean_rows = int(meta.get("clean_rows") or len(expenses_all))
dirty_rows = meta.get("dirty_rows")
clean_rate = (clean_rows / total_rows * 100.0) if (total_rows and total_rows > 0) else None

# 参数变更未重跑时在主区顶部显示提示条
if params_dirty:
    st.warning("审计程序参数已变更，请点击右侧按钮按新参数重新执行审计。")

# 主区页头：标题 + 按钮组（克制简洁，避免窄屏截断）
head_left, head_bench, head_wp, head_right = st.columns([2.0, 0.95, 1.05, 1.15], gap="small")
with head_left:
    st.markdown(
        f'<div class="lg-page-title" style="margin-bottom:0.35rem;font-size:1.45rem;">内部审计作业工作台（批次 #{batch_id}）</div>',
        unsafe_allow_html=True,
    )
with head_bench:
    if st.button("验证基准", type="secondary", width="stretch", key="top_benchmark_btn"):
        _show_benchmark_dialog()
with head_wp:
    with st.popover("导出工作底稿", width="stretch"):
        st.caption("按需生成包含审计结论汇总、疑点复核、银企对账差异与部门汇总表的 4 页签 Excel 审计工作底稿。")
        if st.button(
            "生成审计工作底稿 (.xlsx)",
            type="primary",
            width="stretch",
            disabled=not backend_online,
            key="popover_gen_wp",
        ):
            try:
                with st.spinner("正在生成 Excel 审计工作底稿..."):
                    st.session_state["workpaper_bytes"] = client.download_batch_workpaper(batch_id)
            except APIClientError as exc:
                st.error(exc.message)
        if st.session_state["workpaper_bytes"] is not None:
            st.download_button(
                label="下载 .xlsx 文件 ↑",
                data=st.session_state["workpaper_bytes"],
                file_name=f"ledger_guard_batch_{batch_id}_workpaper.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
                key="popover_dl_wp",
            )
with head_right:
    if params_dirty:
        if st.button("按新参数重跑审计", type="primary", width="stretch", key="top_rerun"):
            try:
                with st.spinner("正在按新参数重新执行审计程序..."):
                    _run_audit_upload(
                        client,
                        st.session_state["last_file_name"],
                        st.session_state["last_file_bytes"],
                        current_params,
                    )
                st.rerun()
            except APIClientError as exc:
                st.error(exc.message)
    else:
        if st.button("出具审计报告", type="primary", width="stretch", key="top_gen_ai"):
            try:
                with st.spinner("正在编制内部审计报告并核对审计底稿数据..."):
                    report_res = client.generate_batch_report(batch_id)
                    st.session_state["ai_report"] = report_res
                _show_ai_report_dialog(report_res, batch_id)
            except APIClientError as exc:
                st.warning(exc.message)

# 顶部 4 项无框极简 KPI（干净「指标名 + 核心数字」两层结构，彻底去掉多余浅灰副文）
k1, k2, k3, k4 = st.columns([1.25, 1.25, 0.82, 0.82], gap="small")
with k1:
    st.markdown(
        render_kpi_card(
            "审计总体金额",
            f"¥{metrics['total_amount']:,.2f}",
            accent_color="#1A56FF",
        ),
        unsafe_allow_html=True,
    )
with k2:
    has_high = metrics["high_alert_count"] > 0
    exp_color = "#E11D48" if has_high else ("#D97706" if metrics["risk_amount"] > 0 else "#059669")
    st.markdown(
        render_kpi_card(
            "例外事项金额（去重）",
            f"¥{metrics['risk_amount']:,.2f}",
            accent_color=exp_color,
            value_color=exp_color if metrics["risk_amount"] > 0 else "#0F172A",
        ),
        unsafe_allow_html=True,
    )
with k3:
    alert_color = "#E11D48" if has_high else ("#D97706" if relevant_alerts else "#059669")
    st.markdown(
        render_kpi_card(
            "审计疑点事项",
            f"{len(relevant_alerts)} 项",
            accent_color=alert_color,
            value_color=alert_color if relevant_alerts else "#059669",
        ),
        unsafe_allow_html=True,
    )
with k4:
    d_val = f"{dirty_rows} 条" if (dirty_rows is not None and clean_rate is not None) else "—"
    d_col = "#059669" if dirty_rows == 0 else ("#D97706" if dirty_rows else "#64748B")
    st.markdown(
        render_kpi_card("数据完整性剔除", d_val, accent_color=d_col, show_divider=False),
        unsafe_allow_html=True,
    )

st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)

tab_overview, tab_drilldown, tab_raw, tab_ai, tab_recon = st.tabs(
    ["审计概览", "审计疑点与复核", "明细账穿透核查", "内部审计报告", "银企对账核验"]
)

# ==============================================================================
# Tab 1: 审计概览
# ==============================================================================
with tab_overview:
    st.markdown("<div style='height:0.5rem;'></div>", unsafe_allow_html=True)
    row1_left, row1_right = st.columns([1.4, 1], gap="large")
    with row1_left:
        st.markdown(
            '<div class="lg-widget-head"><span class="lg-widget-title">各部门未见异常金额与例外事项金额对比</span></div>',
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_department_bar_chart(dept_breakdown),
            width="stretch",
            theme=None,
            config={"displayModeBar": False},
        )
    with row1_right:
        st.markdown(
            '<div class="lg-widget-head"><span class="lg-widget-title">审计程序例外事项分布</span></div>',
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_alert_rule_bar_chart(relevant_alerts),
            width="stretch",
            theme=None,
            config={"displayModeBar": False},
        )

    st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)

    row2_left, row2_right = st.columns([1.4, 1], gap="large")
    with row2_left:
        st.markdown(
            '<div class="lg-widget-head"><span class="lg-widget-title">审计期间发生额与异常时点趋势</span></div>',
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_daily_trend_chart(metrics["daily_trend"]),
            width="stretch",
            theme=None,
            config={"displayModeBar": False},
        )
    with row2_right:
        st.markdown(
            '<div class="lg-widget-head"><span class="lg-widget-title">重点关注审计疑点（前 3 项）</span></div>',
            unsafe_allow_html=True,
        )
        top_vouchers = investigation_queue[:3]
        if not top_vouchers:
            st.success("当前审计批次未见重点关注疑点。")
        else:
            for item in top_vouchers:
                sev_key = "high" if item["risk_level"] in ("CRITICAL", "HIGH") else "medium"
                score_label = f"{item['risk_score']}分 · {item['risk_level_label']}"
                rules_txt = " + ".join(item["rule_labels"])
                st.markdown(
                    render_priority_risk_card(
                        rule_label=rules_txt,
                        severity=sev_key,
                        department=item["department"],
                        vouchers_text=f"{item['voucher_id']}（{score_label}）",
                        rows_text=f"第{item['row_number']}行",
                        amount_text=f"¥{item['amount']:,.2f}",
                        summary=item["alerts"][0].get("summary", "") if item["alerts"] else "",
                    ),
                    unsafe_allow_html=True,
                )

    st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="lg-widget-head"><span class="lg-widget-title">各部门费用总体及审计疑点汇总表</span></div>',
        unsafe_allow_html=True,
    )
    if dept_breakdown:
        grand_total = float(metrics["total_amount"]) if metrics["total_amount"] > 0 else 0.0
        table_rows = [
            {
                "部门": d["department"],
                "有效样本笔数": d["expense_count"],
                "总体金额": f"¥{d['total_amount']:,.2f}",
                "例外事项金额（去重）": f"¥{d['risk_amount']:,.2f}",
                "疑点项数": d["alert_count"],
                "总额占比": round((float(d["total_amount"]) / grand_total * 100.0) if grand_total > 0 else 0.0, 1),
            }
            for d in dept_breakdown
        ]
        st.dataframe(
            pd.DataFrame(table_rows),
            width="stretch",
            hide_index=True,
            column_config={
                "有效样本笔数": st.column_config.NumberColumn("有效样本笔数", format="%d 笔"),
                "疑点项数": st.column_config.NumberColumn("疑点项数", format="%d 项"),
                "总额占比": st.column_config.ProgressColumn("总额占比", format="%.1f%%", min_value=0, max_value=100),
            },
        )
    else:
        st.info("当前筛选条件下暂无部门数据。")

# ==============================================================================
# Tab 2: 邮箱式左右分屏 360° 原地核查工作台（@st.fragment 不跳屏）
# ==============================================================================
with tab_drilldown:
    _render_investigation_workbench(
        client=client,
        batch_id=batch_id,
        backend_online=backend_online,
        source_mode=source_mode,
        selected_depts=selected_depts,
        all_depts=all_depts,
    )

# ==============================================================================
# Tab 3: 原始流水核查
# ==============================================================================
with tab_raw:
    if not expenses_all:
        st.info("当前批次暂无合法入库的原始流水。")
    else:
        applied_mat = Decimal(
            str((st.session_state["applied_params"] or {}).get("materiality_threshold", 0))
        )
        applied_timing = bool(
            (st.session_state["applied_params"] or {}).get("enable_timing_rules", False)
        )
        r1, r2, r3, r4 = st.columns([1.1, 1, 1.5, 1])
        all_cats = ["全部类别"] + sorted(
            {str(e.get("category", "")) for e in expenses_all if e.get("category")}
        )
        with r1:
            selected_cat = st.selectbox("费用类别", options=all_cats, key="raw_cat")
        with r2:
            status_filter = st.selectbox(
                "审计状态",
                options=["全部样本", "存在审计疑点", "低于重要性水平", "未见异常"],
                key="raw_status",
            )
        with r3:
            raw_kw = st.text_input("搜索凭证 / 往来单位 / 摘要", placeholder="例如：V2026-0015、携程", key="raw_kw").strip()

        raw_rows = []
        raw_severities: list[str] = []
        for e in expenses_all:
            dept = str(e.get("department", ""))
            if selected_depts and dept not in selected_depts:
                continue
            cat = str(e.get("category", ""))
            if selected_cat != "全部类别" and cat != selected_cat:
                continue
            vid = str(e.get("voucher_id", ""))
            rn = int(e.get("row_number", 0))
            key = vid or f"row:{rn}"
            hits = flagged_rules_by_key.get(key, [])

            if hits:
                labels = list(dict.fromkeys(h[1] for h in hits))
                sev = "high" if any(h[2] == "high" for h in hits) else "medium"
                status_text = f"疑点：{' / '.join(labels)}"
            elif is_low_amount_denoised_candidate(e, applied_mat, applied_timing):
                sev = "denoised"
                status_text = f"低于重要性水平（< ¥{applied_mat}）"
            else:
                sev = "clean"
                status_text = "未见异常"

            if status_filter == "存在审计疑点" and sev not in ("high", "medium"):
                continue
            if status_filter == "低于重要性水平" and sev != "denoised":
                continue
            if status_filter == "未见异常" and sev != "clean":
                continue
            if raw_kw:
                haystack = f"{vid} {e.get('vendor', '')} {e.get('note', '')} {dept}".lower()
                if raw_kw.lower() not in haystack:
                    continue

            raw_rows.append(
                {
                    "原始行号": rn,
                    "凭证号": vid,
                    "日期": e.get("expense_date", ""),
                    "部门": dept,
                    "费用类别": cat,
                    "供应商": e.get("vendor", ""),
                    "金额（元）": f"¥{e.get('amount', '0.00')}",
                    "备注": e.get("note", ""),
                    "审计状态": status_text,
                }
            )
            raw_severities.append(sev)

        with r4:
            st.markdown("<div style='height:1.86rem;'></div>", unsafe_allow_html=True)
            if raw_rows:
                buf = io.StringIO()
                writer = csv.DictWriter(buf, fieldnames=list(raw_rows[0].keys()))
                writer.writeheader()
                writer.writerows(raw_rows)
                st.download_button(
                    label="导出当前流水 CSV ↑",
                    data=buf.getvalue().encode("utf-8-sig"),
                    file_name=f"expenses_batch_{batch_id}.csv",
                    mime="text/csv",
                    width="stretch",
                )

        st.caption(f"显示 {len(raw_rows)} 笔 / 共 {len(expenses_all)} 笔合法入库流水")
        if raw_rows:
            df_raw = pd.DataFrame(raw_rows)

            def _style_status_col(col: pd.Series) -> list[str]:
                styles = []
                for sev in raw_severities:
                    if sev == "high":
                        styles.append("color: #E11D48; background-color: #FFF1F2; font-weight: 600;")
                    elif sev == "medium":
                        styles.append("color: #D97706; background-color: #FFFBEB; font-weight: 600;")
                    elif sev == "denoised":
                        styles.append("color: #64748B; background-color: #F1F5F9; font-weight: 500;")
                    else:
                        styles.append("color: #059669; background-color: #ECFDF5; font-weight: 500;")
                return styles

            styled_df = df_raw.style.apply(_style_status_col, subset=["审计状态"])
            st.dataframe(styled_df, width="stretch", hide_index=True, height=460)
        else:
            st.warning("当前筛选条件下没有匹配的原始流水。")

# ==============================================================================
# Tab 4: 内部审计报告（报告纸张容器完整包裹元数据 + 交叉核对状态 + 正文）
# ==============================================================================
with tab_ai:
    a1, a2 = st.columns([1.4, 3.6])
    with a1:
        if st.button("出具专项内部审计报告", type="primary", width="stretch", key="tab_gen_ai"):
            try:
                with st.spinner("正在依据审计底稿编制专项内部审计报告..."):
                    st.session_state["ai_report"] = client.generate_batch_report(batch_id)
            except APIClientError as exc:
                if exc.status_code == 503:
                    st.warning(
                        f"**尚未配置报告生成服务密钥（HTTP 503）**\n\n{exc.message}\n\n"
                        "配置完成后重启后端 `uvicorn src.api:app --reload` 即可使用。"
                    )
                elif exc.status_code == 502:
                    st.error(f"**上游服务异常（HTTP 502）**\n\n{exc.message}")
                else:
                    st.error(exc.message)

    ai_report: dict[str, Any] | None = st.session_state["ai_report"]
    with a2:
        if ai_report is not None:
            st.download_button(
                label="导出审计报告 (.md)",
                data=str(ai_report.get("report_markdown", "")).encode("utf-8"),
                file_name=f"ledgerguard_report_batch_{batch_id}.md",
                mime="text/markdown",
            )

    if ai_report is None:
        st.info("点击「出具专项内部审计报告」后，左栏展示正式内部审计报告，右栏按程序分类展示支持性审计证据索引。")
    else:
        rep_left, rep_right = st.columns([1.62, 1], gap="large")
        with rep_left:
            model_name = str(ai_report.get("model", "unknown"))
            gen_time = _format_human_ts(str(ai_report.get("generated_at", "")))
            source_file = str(ai_report.get("source_file", f"batch_{batch_id}.csv"))
            verification = ai_report.get("verification")
            structured = ai_report.get("structured_report")
            with st.container(border=True):
                st.markdown(
                    render_memo_header(
                        batch_id=batch_id,
                        source_file=source_file,
                        model_name=model_name,
                        human_ts=gen_time,
                        verification=verification,
                    ),
                    unsafe_allow_html=True,
                )
                _render_guardrail_issues_only(verification)
                if isinstance(structured, dict) and structured.get("executive_summary"):
                    st.markdown(render_big4_executive_strip(structured), unsafe_allow_html=True)
                    st.markdown("#### 一、管理层摘要")
                    st.markdown(str(structured.get("management_summary") or ""))
                    st.markdown("#### 二、主要审计发现与 4C 分析")
                    st_findings = structured.get("findings") or []
                    if not st_findings:
                        st.success("本批次未检出规则异常。")
                    else:
                        for fd in st_findings:
                            st.markdown(render_big4_finding_card(fd), unsafe_allow_html=True)
                    st_actions = structured.get("action_plan") or []
                    if st_actions:
                        st.markdown("#### 三、管理层整改行动计划")
                        action_df = pd.DataFrame(
                            [
                                {
                                    "编号": a.get("finding_id", ""),
                                    "等级": a.get("rating", ""),
                                    "控制缺陷": a.get("title", ""),
                                    "责任岗位": a.get("owner", ""),
                                    "完成时限": a.get("due_date", ""),
                                }
                                for a in st_actions
                            ]
                        )
                        st.dataframe(action_df, width="stretch", hide_index=True)
                    st.markdown("#### 四、积极观察与审计固有局限")
                    for pos in structured.get("positive_observations") or []:
                        st.markdown(f"- {pos}")
                    st.caption(f"范围与局限性：{structured.get('scope_and_limitations', '')}")
                else:
                    st.markdown(str(ai_report.get("report_markdown", "")))
                st.markdown(
                    '<div class="lg-memo-footer">附件：右侧支持性审计证据索引 · 标准四页签 Excel 审计工作底稿</div>',
                    unsafe_allow_html=True,
                )

        with rep_right:
            st.markdown('<div class="lg-widget-title" style="margin-bottom:0.65rem;">支持性审计证据索引</div>', unsafe_allow_html=True)
            evidence_refs = ai_report.get("evidence_refs", [])
            if not evidence_refs:
                st.success("本批次无异常告警，证据清单为空。")
            else:
                st.markdown(render_grouped_evidence_list(evidence_refs), unsafe_allow_html=True)

# ==============================================================================
# Tab 5: 银企对账核验（4 轮分层核销 + 往来单位名称归并 + 汇总付款勾稽）
# ==============================================================================
with tab_recon:
    st.markdown("<div style='height:0.45rem;'></div>", unsafe_allow_html=True)

    if st.session_state["reconciliation"] is None and source_mode == "history" and backend_online:
        try:
            st.session_state["reconciliation"] = client.get_batch_reconciliation(batch_id)
        except APIClientError:
            pass

    rc1, rc2, rc3, rc4 = st.columns([1.7, 0.95, 1.15, 1.5], gap="medium")
    with rc1:
        bank_file = st.file_uploader(
            "上传银行对账单（.csv）",
            type=["csv"],
            key="bank_csv_uploader",
        )
    with rc2:
        tolerance_days = st.number_input(
            "未达账项宽限期（日）",
            min_value=0,
            max_value=15,
            value=3,
            step=1,
            key="bank_tolerance_days",
        )
    with rc3:
        st.markdown("<div style='height:1.72rem;'></div>", unsafe_allow_html=True)
        run_recon_btn = st.button(
            "执行银企流水核对",
            type="primary",
            width="stretch",
            disabled=not backend_online,
            key="btn_run_recon",
        )
    with rc4:
        st.markdown("<div style='height:1.72rem;'></div>", unsafe_allow_html=True)
        demo_recon_btn = st.button(
            "载入银行对账单样本",
            type="secondary",
            width="stretch",
            disabled=not backend_online,
            key="btn_demo_recon",
        )

    opt_c1, opt_c2, opt_c3, _ = st.columns([1.45, 1.3, 1.25, 1.05], gap="medium")
    with opt_c1:
        st.markdown("<div style='height:1.68rem;'></div>", unsafe_allow_html=True)
        enable_consolidated = st.checkbox(
            "启用汇总付款勾稽（多笔对一笔）",
            value=True,
            key="bank_enable_consolidated",
        )
    with opt_c2:
        st.markdown("<div style='height:1.68rem;'></div>", unsafe_allow_html=True)
        enable_fuzzy_party = st.checkbox(
            "启用往来单位名称归并",
            value=True,
            key="bank_enable_fuzzy_party",
        )
    with opt_c3:
        fee_tolerance_yuan = st.number_input(
            "银行手续费差异容限（元）",
            min_value=0.0,
            max_value=50.0,
            value=5.0,
            step=1.0,
            format="%.2f",
            key="bank_fee_tolerance_yuan",
        )

    if run_recon_btn:
        if bank_file is None:
            st.warning("请先上传银行对账单（.csv），或点击「载入银行对账单样本」。")
        else:
            try:
                with st.spinner("正在执行银企流水勾稽与余额试算..."):
                    st.session_state["reconciliation"] = client.upload_bank_reconciliation(
                        batch_id=batch_id,
                        filename=bank_file.name,
                        file_bytes=bank_file.getvalue(),
                        date_tolerance_days=int(tolerance_days),
                        enable_consolidated_matching=bool(enable_consolidated),
                        fee_tolerance_yuan=f"{fee_tolerance_yuan:.2f}",
                        enable_fuzzy_counterparty=bool(enable_fuzzy_party),
                    )
                    st.session_state["workpaper_bytes"] = None
            except APIClientError as exc:
                st.error(exc.message)

    if demo_recon_btn:
        try:
            demo_bank_name, demo_bank_bytes = get_demo_bank_csv_bytes()
            with st.spinner("正在执行银企流水勾稽与余额试算..."):
                st.session_state["reconciliation"] = client.upload_bank_reconciliation(
                    batch_id=batch_id,
                    filename=demo_bank_name,
                    file_bytes=demo_bank_bytes,
                    date_tolerance_days=int(tolerance_days),
                    enable_consolidated_matching=bool(enable_consolidated),
                    fee_tolerance_yuan=f"{fee_tolerance_yuan:.2f}",
                    enable_fuzzy_counterparty=bool(enable_fuzzy_party),
                )
                st.session_state["workpaper_bytes"] = None
        except APIClientError as exc:
            st.error(exc.message)

    recon_data: dict[str, Any] | None = st.session_state["reconciliation"]
    if recon_data is None:
        st.info("上传外部银行对账单（.csv）或点击「载入银行对账单样本」，即可执行银企流水勾稽与余额试算，支持汇总付款（多笔对一笔）与银行手续费差异容限。")
    else:
        r_sum = recon_data.get("summary", {})
        r_items = recon_data.get("items", [])

        book_total_dec = Decimal(str(r_sum.get("book_total", "0.00")))
        bank_total_dec = Decimal(str(r_sum.get("bank_total", "0.00")))
        net_diff_dec = Decimal(str(r_sum.get("net_diff", "0.00")))
        matched_cnt = int(r_sum.get("matched_count", 0))
        mismatch_cnt = int(r_sum.get("mismatch_count", 0))
        book_only_cnt = int(r_sum.get("book_only_count", 0))
        bank_only_cnt = int(r_sum.get("bank_only_count", 0))
        match_rate = float(r_sum.get("match_rate", 0.0))
        diff_total_cnt = mismatch_cnt + book_only_cnt + bank_only_cnt
        cons_groups_cnt = int(r_sum.get("consolidated_group_count", 0))
        fee_adj_cnt = int(r_sum.get("fee_adjusted_count", 0))

        st.markdown("<div style='height:0.55rem;'></div>", unsafe_allow_html=True)
        rk1, rk2, rk3, rk4 = st.columns(4, gap="medium")
        with rk1:
            st.markdown(
                render_kpi_card("账面发生总额", f"¥{book_total_dec:,.2f}", accent_color="#1A56FF"),
                unsafe_allow_html=True,
            )
        with rk2:
            st.markdown(
                render_kpi_card("银行对账单实付总额", f"¥{bank_total_dec:,.2f}", accent_color="#0F172A"),
                unsafe_allow_html=True,
            )
        with rk3:
            rate_color = "#059669" if match_rate >= 95.0 else ("#D97706" if match_rate >= 80.0 else "#E11D48")
            st.markdown(
                render_kpi_card(
                    "银企勾稽率",
                    f"{match_rate:.1f}%",
                    accent_color=rate_color,
                    value_color=rate_color,
                ),
                unsafe_allow_html=True,
            )
        with rk4:
            diff_color = "#E11D48" if (mismatch_cnt > 0 or book_only_cnt > 0) else ("#D97706" if bank_only_cnt > 0 else "#059669")
            st.markdown(
                render_kpi_card(
                    "核对差异项数",
                    f"{diff_total_cnt} 项",
                    accent_color=diff_color,
                    value_color=diff_color,
                    show_divider=False,
                ),
                unsafe_allow_html=True,
            )

        balance_text = "银企余额试算平衡" if r_sum.get("is_balanced") else "银企余额试算不平"
        st.caption(balance_text)

        # 汇总付款勾稽明细（存在合并组时默认展开）
        cons_groups = group_consolidated_reconciliation(r_items)
        if cons_groups:
            with st.expander(f"汇总付款勾稽流向（共 {len(cons_groups)} 组）", expanded=True):
                for grp in cons_groups:
                    st.markdown(render_consolidated_group_card(grp), unsafe_allow_html=True)

        st.markdown("<div style='height:0.35rem;'></div>", unsafe_allow_html=True)
        status_label_map = {
            "MATCHED": "已勾稽",
            "AMOUNT_MISMATCH": "金额差异",
            "BOOK_ONLY": "企付银未付（有账无银）",
            "BANK_ONLY": "银付企未付（有银无账）",
        }
        rf1, rf2 = st.columns([1.2, 2.0])
        with rf1:
            recon_filter = st.selectbox(
                "按对账状态筛选",
                options=["全部", "仅看差异", "金额差异", "企付银未付（有账无银）", "银付企未付（有银无账）", "已勾稽"],
                index=1 if diff_total_cnt > 0 else 0,
                key="recon_status_filter",
            )
        with rf2:
            recon_kw = st.text_input(
                "搜索凭证号 / 银行流水号 / 往来单位",
                placeholder="例如：V2026-0024、BNK2026、携程",
                key="recon_kw_filter",
            ).strip()

        recon_rows: list[dict[str, Any]] = []
        recon_statuses: list[str] = []
        for item in r_items:
            st_code = str(item.get("match_status", ""))
            st_label = status_label_map.get(st_code, st_code)

            if recon_filter == "仅看差异" and st_code == "MATCHED":
                continue
            if recon_filter in ("金额差异", "企付银未付（有账无银）", "银付企未付（有银无账）", "已勾稽") and st_label != recon_filter:
                continue

            vid = item.get("voucher_id") or "—"
            btx = item.get("bank_tx_id") or "—"
            party = item.get("vendor") or item.get("counterparty") or "—"
            dt_text = item.get("expense_date") or item.get("tx_date") or "—"
            if item.get("expense_date") and item.get("tx_date") and item["expense_date"] != item["tx_date"]:
                dt_text = f"{item['expense_date']} / {item['tx_date']}"

            if recon_kw:
                haystack = f"{vid} {btx} {party} {item.get('match_note', '')}".lower()
                if recon_kw.lower() not in haystack:
                    continue

            recon_rows.append(
                {
                    "对账状态": st_label,
                    "凭证号": vid,
                    "银行流水号": btx,
                    "日期（账/银）": dt_text,
                    "往来单位": party,
                    "账面金额": f"¥{Decimal(str(item.get('book_amount', '0.00'))):,.2f}",
                    "银行金额": f"¥{Decimal(str(item.get('bank_amount', '0.00'))):,.2f}",
                    "差额（账-银）": f"¥{Decimal(str(item.get('diff_amount', '0.00'))):,.2f}",
                    "核对说明": item.get("match_note", ""),
                }
            )
            recon_statuses.append(st_code)

        st.caption(f"显示 {len(recon_rows)} 条 / 共 {len(r_items)} 条核对记录")
        if recon_rows:
            df_recon = pd.DataFrame(recon_rows)

            def _style_recon_status(col: pd.Series) -> list[str]:
                styles: list[str] = []
                for code in recon_statuses:
                    if code == "MATCHED":
                        styles.append("color: #059669; background-color: #ECFDF5; font-weight: 500;")
                    elif code in ("AMOUNT_MISMATCH", "BOOK_ONLY"):
                        styles.append("color: #E11D48; background-color: #FFF1F2; font-weight: 600;")
                    else:
                        styles.append("color: #D97706; background-color: #FFFBEB; font-weight: 600;")
                return styles

            styled_recon = df_recon.style.apply(_style_recon_status, subset=["对账状态"])
            st.dataframe(
                styled_recon,
                width="stretch",
                hide_index=True,
                height=460,
                column_config={
                    "对账状态": st.column_config.TextColumn("对账状态", width=110),
                    "凭证号": st.column_config.TextColumn("凭证号", width=110),
                    "银行流水号": st.column_config.TextColumn("银行流水号", width=120),
                    "日期（账/银）": st.column_config.TextColumn("日期（账/银）", width=170),
                    "往来单位": st.column_config.TextColumn("往来单位", width=115),
                    "账面金额": st.column_config.TextColumn("账面金额", width=95),
                    "银行金额": st.column_config.TextColumn("银行金额", width=95),
                    "差额（账-银）": st.column_config.TextColumn("差额（账-银）", width=95),
                    "核对说明": st.column_config.TextColumn("核对说明", width=260),
                },
            )
        else:
            st.success("当前筛选条件下无对应记录。")
