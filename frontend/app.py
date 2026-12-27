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
from frontend.demo_data import (
    build_bank_template_xlsx_bytes,
    build_expense_template_xlsx_bytes,
    get_demo_bank_csv_bytes,
    get_demo_csv_bytes,
)
from frontend.metrics import (
    build_voucher_investigation_queue,
    calculate_risk_exposure,
    group_consolidated_reconciliation,
    is_low_amount_denoised_candidate,
    summarize_finding_review_status,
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
        "last_reviewer": "",
        "inv_table_version": 0,
        "reversal_pairs": [],
        "unmatched_reversals": [],
        "history_batches_cache": None,
        "report_docx_bytes": None,
        "active_procedures": [],
        "skipped_procedures": [],
        "table_reconciliation": None,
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
    st.session_state["reversal_pairs"] = upload_res.get("reversal_pairs", [])
    st.session_state["unmatched_reversals"] = upload_res.get("unmatched_reversals", [])
    st.session_state["active_procedures"] = upload_res.get("active_procedures", [])
    st.session_state["skipped_procedures"] = upload_res.get("skipped_procedures", [])
    st.session_state["table_reconciliation"] = upload_res.get("table_reconciliation")
    st.session_state["expenses"] = expenses_res.get("expenses", [])
    st.session_state["ai_report"] = None
    st.session_state["report_docx_bytes"] = None
    st.session_state["history_batches_cache"] = None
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
    st.session_state["reversal_pairs"] = []
    st.session_state["unmatched_reversals"] = []
    st.session_state["expenses"] = expenses
    st.session_state["ai_report"] = None
    st.session_state["report_docx_bytes"] = None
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
        allow_reversals=params["allow_reversals"],
        split_threshold=str(params["split_threshold"]),
        exempt_travel_weekend=params["exempt_travel_weekend"],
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


@st.cache_data(ttl=15, show_spinner=False)
def _cached_check_health(api_url: str) -> tuple[bool, str]:
    """轻量缓存后端健康检查（15s），避免每次交互阻塞发起 /health 请求。"""
    try:
        health = LedgerGuardAPIClient(base_url=api_url).check_health()
        return True, str(health.get("version", "unknown"))
    except APIClientError:
        return False, ""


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


def _render_audit_report_paper(
    report: dict[str, Any],
    batch_id: int,
    alerts_all: list[dict[str, Any]],
) -> None:
    """共用四大标准内部审计报告纸张渲染器（同时用于 Tab 4 与顶栏预览弹窗）。"""
    model_name = str(report.get("model", "unknown"))
    gen_time = _format_human_ts(str(report.get("generated_at", "")))
    source_file = str(report.get("source_file", f"batch_{batch_id}.csv"))
    verification = report.get("verification")
    structured = report.get("structured_report")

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
            finding_alert_ids_map: dict[str, list[Any]] = {}
            if not st_findings:
                st.success("本批次未检出规则异常。")
            else:
                for fd in st_findings:
                    f_id = str(fd.get("finding_id") or "")
                    if f_id:
                        finding_alert_ids_map[f_id] = list(fd.get("alert_ids") or [])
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
                            "当前复核状态": summarize_finding_review_status(
                                finding_alert_ids_map.get(str(a.get("finding_id") or ""), []),
                                alerts_all,
                            ),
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
            st.markdown(str(report.get("report_markdown", "")))
        st.markdown(
            '<div class="lg-memo-footer">附件：右侧支持性审计证据索引 · 标准四页签 Excel 审计工作底稿</div>',
            unsafe_allow_html=True,
        )


@st.dialog("专项内部审计报告预览", width="large")
def _show_ai_report_dialog(report: dict[str, Any], batch_id: int) -> None:
    _render_audit_report_paper(report, batch_id, st.session_state.get("alerts", []))
    st.download_button(
        label="导出审计报告 (.md)",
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
        st.success("当前筛选条件下没有待复核疑点凭证。")
    else:
        left_col, right_col = st.columns([1.05, 1.35], gap="large")
        with left_col:
            st.caption(f"待复核疑点队列：{len(filtered_queue)} 张")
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
            tbl_version = int(st.session_state.get("inv_table_version", 0))
            event = st.dataframe(
                pd.DataFrame(q_rows),
                width="stretch",
                hide_index=True,
                height=540,
                on_select="rerun",
                selection_mode="single-row",
                key=f"inv_queue_table_{tbl_version}",
                column_config={
                    "风险分": st.column_config.NumberColumn("风险分", format="%d 分", width="small"),
                    "规则数": st.column_config.NumberColumn("规则数", format="%d", width="small"),
                },
            )
            sel_rows = event.selection.rows if event and getattr(event, "selection", None) else []
            if sel_rows and sel_rows[0] < len(filtered_queue):
                selected_idx = sel_rows[0]
            else:
                # 默认优先定位到下一条「待复核」凭证
                pending_idx = next(
                    (idx for idx, it in enumerate(filtered_queue) if it["review_status"] == "PENDING"),
                    0,
                )
                selected_idx = pending_idx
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

                # 2. 审计程序核查依据区
                st.markdown("**审计程序核查依据**")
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

                # 原地查看该往来单位本批次全部明细
                match_vendors: set[str] = set()
                cur_vendor_norm = str(current.get("vendor") or "").strip().lower()
                if cur_vendor_norm and cur_vendor_norm != "—":
                    match_vendors.add(cur_vendor_norm)
                for _al in current["alerts"]:
                    _det = _al.get("details") or {}
                    _v_inv = _det.get("vendors_involved") or (_det.get("group") or {}).get("vendors_involved")
                    if isinstance(_v_inv, list):
                        for _vn in _v_inv:
                            _s = str(_vn or "").strip().lower()
                            if _s:
                                match_vendors.add(_s)

                same_vendor_rows = [
                    {
                        "标记": "当前凭证" if str(e.get("voucher_id") or "") == current["voucher_id"] else "",
                        "日期": e.get("expense_date", ""),
                        "凭证号": e.get("voucher_id", ""),
                        "部门": e.get("department", ""),
                        "类别": e.get("category", ""),
                        "往来单位": e.get("vendor", ""),
                        "金额（元）": f"¥{Decimal(str(e.get('amount', '0.00'))):,.2f}",
                        "备注": e.get("note", ""),
                    }
                    for e in expenses_now
                    if match_vendors and str(e.get("vendor") or "").strip().lower() in match_vendors
                ]
                with st.expander(f"查看该往来单位本批次全部明细（{len(same_vendor_rows)} 笔）", expanded=False):
                    if same_vendor_rows:
                        st.dataframe(pd.DataFrame(same_vendor_rows), width="stretch", hide_index=True)
                    else:
                        st.caption("未在本批次明细中匹配到该往来单位的其他记录。")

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

                # 快捷短语填入（点击直接写入下方核查依据与说明输入框）
                comment_key = f"inv_comment_{vid_key}_{target_alert.get('id')}"
                if comment_key not in st.session_state:
                    st.session_state[comment_key] = str(target_alert.get("review_comment") or "")
                quick_phrases = [
                    "已核对原始发票及审批单，属合理支出",
                    "疑似重复列支，待财务核查付款状态",
                    "缺少合同或验收附件，退回补充资料",
                ]
                qp_cols = st.columns(3, gap="small")
                for idx_p, phrase in enumerate(quick_phrases):
                    with qp_cols[idx_p]:
                        short_lbl = ["核对无误", "疑似重复", "附件缺失"][idx_p]
                        if st.button(short_lbl, key=f"qp_{vid_key}_{target_alert.get('id')}_{idx_p}", help=phrase, width="stretch"):
                            st.session_state[comment_key] = phrase

                saved_reviewer_val = str(target_alert.get("reviewer") or "").strip()
                default_reviewer = saved_reviewer_val or str(st.session_state.get("last_reviewer") or "")

                with st.form(key=f"inv_review_form_{vid_key}_{target_alert.get('id')}"):
                    fc1, fc2 = st.columns([1, 1])
                    with fc1:
                        new_lbl = st.selectbox("复核结论", options=st_choices, index=default_idx)
                    with fc2:
                        new_reviewer = st.text_input(
                            "复核人",
                            value=default_reviewer,
                            placeholder="例如：王审计",
                        )
                    new_comment = st.text_input(
                        "核查依据与说明",
                        key=comment_key,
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
                        reviewer_clean = new_reviewer.strip()
                        updated_map: dict[int, dict[str, Any]] = {}
                        try:
                            for t_al in targets:
                                t_id = int(t_al["id"])
                                updated_map[t_id] = client.update_alert_review(
                                    alert_id=t_id,
                                    review_status=new_code,
                                    reviewer=reviewer_clean,
                                    review_comment=new_comment.strip(),
                                )
                            st.session_state["alerts"] = [
                                updated_map.get(int(a.get("id", -1)), a)
                                for a in st.session_state["alerts"]
                            ]
                            if reviewer_clean:
                                st.session_state["last_reviewer"] = reviewer_clean
                            st.session_state["workpaper_bytes"] = None
                            st.session_state["inv_table_version"] = int(st.session_state.get("inv_table_version", 0)) + 1

                            updated_ids = set(updated_map.keys())
                            has_other_pending = any(
                                a.get("review_status") == "PENDING"
                                and int(a.get("id", -1)) not in updated_ids
                                and any(
                                    str(v) in {it["voucher_id"] for it in filtered_queue}
                                    for v in (
                                        ((a.get("details") or {}).get("voucher_ids") or [])
                                        + ([(a.get("details") or {}).get("voucher_id")] if (a.get("details") or {}).get("voucher_id") else [])
                                    )
                                )
                                for a in st.session_state["alerts"]
                            )
                            if has_other_pending:
                                st.toast("复核记录已保存，已自动切换至下一项待复核凭证")
                            else:
                                st.toast("当前筛选范围内疑点已全部复核完成")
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

    # 红字冲销自动对冲明细（透明展示，绝不暗箱操作）
    rev_pairs = st.session_state.get("reversal_pairs") or []
    unmatched_revs = st.session_state.get("unmatched_reversals") or []
    if rev_pairs or unmatched_revs:
        with st.expander(
            f"红字冲销凭证自动对冲明细（已配对 {len(rev_pairs)} 组 / 未配对 {len(unmatched_revs)} 笔）",
            expanded=False,
        ):
            if rev_pairs:
                st.markdown("**已 1 对 1 自动对冲（不计入重复报销/拆单等规则扫描）**")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "原凭证号": p.get("original_voucher_id", ""),
                                "原单日期": p.get("original_date", ""),
                                "红字凭证号": p.get("reversal_voucher_id", ""),
                                "冲销日期": p.get("reversal_date", ""),
                                "部门": p.get("department", ""),
                                "往来单位": p.get("vendor", ""),
                                "对冲金额（元）": f"¥{Decimal(str(p.get('amount', '0.00'))):,.2f}",
                            }
                            for p in rev_pairs
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
            if unmatched_revs:
                st.markdown("**未找到对应原单的红字 / 退款记录**")
                st.dataframe(
                    pd.DataFrame(
                        [
                            {
                                "原始行号": u.get("row_number", ""),
                                "凭证号": u.get("voucher_id", ""),
                                "日期": u.get("expense_date", ""),
                                "部门": u.get("department", ""),
                                "往来单位": u.get("vendor", ""),
                                "金额（元）": f"¥{Decimal(str(u.get('amount', '0.00'))):,.2f}",
                                "摘要": u.get("note", ""),
                            }
                            for u in unmatched_revs
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )


@st.dialog("数据导入预览与字段确认", width="large")
def _show_ingest_preview_dialog(
    client: LedgerGuardAPIClient,
    filename: str,
    file_bytes: bytes,
    current_params: dict[str, Any],
) -> None:
    try:
        inspect_res = client.inspect_ingest_file(filename, file_bytes, file_kind="expense")
    except APIClientError as exc:
        st.error(exc.message)
        return

    sheets = inspect_res.get("sheets") or []
    sheet_names = [s["name"] for s in sheets]
    sel_sheet = inspect_res.get("selected_sheet") or (sheet_names[0] if sheet_names else "")
    hdr_idx = int(inspect_res.get("header_row_index", 0))

    c1, c2 = st.columns([1.6, 1.0])
    with c1:
        chosen_sheet = st.selectbox(
            "选择工作表（Sheet）",
            options=sheet_names or [sel_sheet],
            index=sheet_names.index(sel_sheet) if sel_sheet in sheet_names else 0,
            key="ing_sheet_sel",
        )
    with c2:
        chosen_hdr_1 = st.number_input(
            "表头所在行号（从 1 开始）",
            min_value=1,
            max_value=50,
            value=hdr_idx + 1,
            step=1,
            key="ing_hdr_row",
        )

    if chosen_sheet != sel_sheet or (chosen_hdr_1 - 1) != hdr_idx:
        try:
            inspect_res = client.inspect_ingest_file(
                filename,
                file_bytes,
                file_kind="expense",
                sheet_name=chosen_sheet,
                header_row_index=int(chosen_hdr_1) - 1,
            )
        except APIClientError as exc:
            st.error(exc.message)
            return

    if inspect_res.get("matched_template"):
        tpl_name = inspect_res["matched_template"].get("template_name", "")
        st.success(f"已自动命中保存的表头模板：{tpl_name}")

    t_recon = inspect_res.get("table_reconciliation") or {}
    if t_recon.get("summary_row_count", 0) > 0:
        src_tot = t_recon.get("source_total") or "—"
        par_tot = t_recon.get("parsed_total") or "0.00"
        diff_tot = t_recon.get("diff_amount") or "—"
        st.info(
            f"已自动剥离 {t_recon['summary_row_count']} 行汇总/页脚行｜"
            f"原表合计：¥{src_tot}｜解析明细汇总：¥{par_tot}｜差额：¥{diff_tot}"
        )

    headers = inspect_res.get("headers") or []
    preview_rows = inspect_res.get("preview_rows") or []
    if preview_rows and headers:
        padded = [r + [""] * max(0, len(headers) - len(r)) for r in preview_rows]
        df_prev = pd.DataFrame([r[: len(headers)] for r in padded], columns=headers)
        st.dataframe(df_prev, width="stretch", hide_index=True, height=220)

    st.markdown("**字段映射确认**")
    field_labels = {
        "voucher_id": "凭证号",
        "expense_date": "日期",
        "department": "部门",
        "category": "费用类别",
        "vendor": "往来单位",
        "amount": "金额（单列）",
        "debit_amount": "借方金额（分列）",
        "credit_amount": "贷方金额（分列）",
        "note": "摘要/备注",
    }
    conf_badge = {
        "HIGH": "已自动匹配",
        "MEDIUM": "建议确认",
        "LOW": "建议确认",
        "NONE": "未提供-将跳过对应程序",
    }
    suggestions = inspect_res.get("mapping_suggestions") or {}
    col_opts = [""] + [h for h in headers if h]
    confirmed_mapping: dict[str, str] = {}

    m_cols = st.columns(3, gap="small")
    for idx_f, (fkey, flabel) in enumerate(field_labels.items()):
        sug = suggestions.get(fkey) or {}
        sug_col = str(sug.get("source_col") or "")
        sug_conf = str(sug.get("confidence") or "NONE")
        with m_cols[idx_f % 3]:
            sel = st.selectbox(
                f"{flabel}（{conf_badge.get(sug_conf, '未提供')}）",
                options=col_opts,
                index=col_opts.index(sug_col) if sug_col in col_opts else 0,
                format_func=lambda x: x if x else "（不映射）",
                key=f"ing_map_{fkey}_{chosen_sheet}_{chosen_hdr_1}",
            )
            if sel:
                confirmed_mapping[fkey] = sel

    save_tpl = st.checkbox("保存为常用表头模板", value=False, key="ing_save_tpl_chk")
    tpl_name_input = ""
    if save_tpl:
        tpl_name_input = st.text_input(
            "模板名称",
            placeholder="例如：金蝶费用明细",
            key="ing_tpl_name",
        ).strip()

    if st.button("确认导入并执行审计", type="primary", width="stretch", key="ing_commit_btn"):
        try:
            with st.spinner("正在执行万能解析、缺列降级审计与结果归档..."):
                upload_res = client.commit_ingest_file(
                    filename=filename,
                    file_bytes=file_bytes,
                    sheet_name=chosen_sheet,
                    header_row_index=int(chosen_hdr_1) - 1,
                    column_mapping=confirmed_mapping,
                    save_template_name=tpl_name_input if save_tpl else "",
                    params=current_params,
                )
                bid = upload_res["batch_id"]
                summary_res = client.get_batch_summary(bid)
                expenses_res = client.get_batch_expenses(bid)
                _apply_upload_result(upload_res, summary_res, expenses_res, filename, file_bytes, current_params)
            st.rerun()
        except APIClientError as exc:
            st.error(exc.message)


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

    client = LedgerGuardAPIClient(base_url=st.session_state["api_url"])
    backend_online, backend_version = _cached_check_health(st.session_state["api_url"])
    if not backend_online:
        st.markdown(
            '<div style="margin-bottom:0.4rem;"><span class="lg-badge lg-badge-high">● 后端服务未连接</span></div>',
            unsafe_allow_html=True,
        )
        st.caption("请先启动：`uvicorn src.api:app --reload`")

    st.divider()
    st.markdown("**1. 被审计数据导入**")
    uploaded_file = st.file_uploader(
        "上传费用明细表（.csv / .xlsx / .xls / .tsv）",
        type=["csv", "xlsx", "xlsm", "xls", "tsv", "txt"],
        label_visibility="collapsed",
    )
    if uploaded_file is not None and backend_online:
        if st.button("预览并确认表结构", type="secondary", width="stretch", key="open_ingest_preview_btn"):
            _show_ingest_preview_dialog(client, uploaded_file.name, uploaded_file.getvalue(), current_params if "current_params" in locals() else {
                "split_window_days": 3,
                "split_threshold": 5000,
                "materiality_threshold": 500,
                "enable_timing_rules": True,
                "exempt_travel_weekend": True,
                "enable_keyword_rules": True,
                "allow_reversals": True,
                "enable_v32_precision": True,
            })
    st.download_button(
        label="下载标准表头模板 (.xlsx)",
        data=build_expense_template_xlsx_bytes(),
        file_name="ledgerguard_expense_template.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch",
        key="dl_expense_tpl",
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
        split_threshold = st.number_input(
            "单笔审批权限线（元）",
            min_value=500,
            max_value=500000,
            value=5000,
            step=500,
            help="同一核查期间内累计金额达到此审批线且单笔低于此线时提示疑似拆分规避审批",
        )
        enable_timing_rules = st.checkbox("非工作日及截止期测试", value=True)
        exempt_travel_weekend = st.checkbox(
            "非工作日测试豁免差旅及交通类",
            value=True,
            help="避免销售及出差人员周末正常住宿交通产生误报，不影响月末大额测试",
        )
        enable_keyword_rules = st.checkbox("凭证摘要异常关键词检查", value=True)
        allow_reversals = st.checkbox(
            "识别红字冲销凭证并自动对冲",
            value=True,
            help="自动配对同单位正负金额冲销单据，避免已冲回记录误报重复报销",
        )
        enable_v32_precision = st.checkbox(
            "启用往来单位名称归并及稳健统计测试",
            value=True,
            help="自动归并相似往来单位简称，并对右偏金额采用对数四分位距与小样本保护",
        )

    current_params = {
        "split_window_days": int(split_window_days),
        "split_threshold": int(split_threshold),
        "materiality_threshold": int(materiality_threshold),
        "enable_timing_rules": bool(enable_timing_rules),
        "exempt_travel_weekend": bool(exempt_travel_weekend),
        "enable_keyword_rules": bool(enable_keyword_rules),
        "allow_reversals": bool(allow_reversals),
        "enable_v32_precision": bool(enable_v32_precision),
    }
    params_dirty = (
        st.session_state["applied_params"] is not None
        and st.session_state["applied_params"] != current_params
        and st.session_state["last_file_bytes"] is not None
    )

    if st.button("执行审计程序", type="primary", width="stretch", disabled=not backend_online):
        if uploaded_file is None:
            st.warning("请先上传费用明细表（.csv 或 .xlsx），或点击下方「载入样本数据」。")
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
        if st.session_state["history_batches_cache"] is None and backend_online:
            try:
                st.session_state["history_batches_cache"] = client.list_batches(limit=50).get("batches", [])
            except APIClientError:
                st.session_state["history_batches_cache"] = []

        if st.button("刷新批次列表", type="secondary", width="stretch", disabled=not backend_online, key="refresh_batches_btn"):
            try:
                st.session_state["history_batches_cache"] = client.list_batches(limit=50).get("batches", [])
            except APIClientError as exc:
                st.error(exc.message)

        batches_list = st.session_state.get("history_batches_cache") or []
        if batches_list:
            batch_labels = {
                int(b["id"]): (
                    f"#{b['id']} · {b.get('source_file', '')} · "
                    f"{_format_human_ts(str(b.get('imported_at', '')))} · "
                    f"已复核 {b.get('reviewed_count', 0)}/{b.get('alert_count', 0)}"
                )
                for b in batches_list
            }
            history_batch_id = st.selectbox(
                "选择历史审计批次",
                options=list(batch_labels.keys()),
                format_func=lambda bid: batch_labels[bid],
                key="history_batch_select",
            )
            if st.button("载入所选批次", type="secondary", width="stretch", disabled=not backend_online, key="load_selected_batch_btn"):
                try:
                    with st.spinner(f"正在查询批次 #{int(history_batch_id)}..."):
                        summary_res = client.get_batch_summary(int(history_batch_id))
                        alerts_res = client.get_batch_alerts(int(history_batch_id))
                        expenses_res = client.get_batch_expenses(int(history_batch_id))
                        _apply_history_result(int(history_batch_id), summary_res, alerts_res, expenses_res)
                except APIClientError as exc:
                    st.error(exc.message)
        else:
            st.caption("暂无历史审计批次，请先导入数据并执行审计程序。")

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

    st.divider()
    with st.expander("系统与连接设置", expanded=False):
        api_url_input = st.text_input(
            "后端服务地址",
            value=st.session_state["api_url"],
            help="FastAPI 后端服务地址",
        ).strip()
        if api_url_input and api_url_input != st.session_state["api_url"]:
            st.session_state["api_url"] = api_url_input
            st.cache_data.clear()
            st.rerun()
        if backend_online:
            st.caption(f"服务状态：在线（v{backend_version}）")
        else:
            st.caption("服务状态：离线")
        if st.button("程序验证基准", type="secondary", width="stretch", key="sidebar_benchmark_btn"):
            _show_benchmark_dialog()

# ==============================================================================
# 主工作区
# ==============================================================================
if st.session_state["batch_id"] is None:
    st.markdown(render_empty_state(), unsafe_allow_html=True)
    _ec1, _ec2, _ec3, _ec4 = st.columns([1.2, 1.35, 1.35, 1.2], gap="small")
    with _ec2:
        if st.button("载入样本数据", type="primary", width="stretch", disabled=not backend_online, key="hero_demo_btn"):
            try:
                demo_name, demo_bytes = get_demo_csv_bytes()
                with st.spinner("正在按当前参数对样本数据执行审计程序..."):
                    _run_audit_upload(client, demo_name, demo_bytes, current_params)
                st.rerun()
            except APIClientError as exc:
                st.error(exc.message)
    with _ec3:
        st.download_button(
            label="下载标准模板",
            data=build_expense_template_xlsx_bytes(),
            file_name="ledgerguard_expense_template.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
            key="hero_tpl_btn",
        )
    st.markdown('<div class="lg-empty-formats">XLSX · XLS · CSV · TSV · HTML</div>', unsafe_allow_html=True)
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

# 主区页头：标题 + 两项纯粹的审计主操作按钮
head_left, head_wp, head_right = st.columns([2.6, 1.05, 1.15], gap="small")
with head_left:
    st.markdown(
        f'<div class="lg-page-title" style="margin-bottom:0.35rem;font-size:1.45rem;">内部审计作业工作台（批次 #{batch_id}）</div>',
        unsafe_allow_html=True,
    )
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
k1, k2, k3, k4 = st.columns([1.2, 1.2, 0.84, 0.98], gap="small")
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
    _skipped_procs = st.session_state.get("skipped_procedures") or []
    if _skipped_procs:
        _skip_txt = "；".join(f"{sp.get('procedure', '')}（{sp.get('reason', '')}）" for sp in _skipped_procs)
        st.info(f"因导入文件缺少部分非核心列，以下程序已自动跳过：{_skip_txt}")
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
                    "往来单位": e.get("vendor", ""),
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

        st.caption(f"显示 {len(raw_rows)} 笔 / 共 {len(expenses_all)} 笔有效样本明细")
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
    a1, a2, a3 = st.columns([1.4, 1.3, 1.1])
    with a1:
        if st.button("出具专项内部审计报告", type="primary", width="stretch", key="tab_gen_ai"):
            try:
                with st.spinner("正在依据审计底稿编制专项内部审计报告..."):
                    st.session_state["ai_report"] = client.generate_batch_report(batch_id)
                    st.session_state["report_docx_bytes"] = None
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
            if st.button("导出 Word 报告 (.docx)", type="secondary", width="stretch", disabled=not backend_online, key="gen_docx_btn"):
                try:
                    structured_cur = ai_report.get("structured_report") or {}
                    live_summary_map = {
                        str(fd.get("finding_id") or ""): summarize_finding_review_status(
                            list(fd.get("alert_ids") or []),
                            alerts_all,
                        )
                        for fd in (structured_cur.get("findings") or [])
                        if fd.get("finding_id")
                    }
                    payload = dict(ai_report)
                    payload["live_review_summary"] = live_summary_map
                    with st.spinner("正在生成 Word (.docx) 审计报告..."):
                        st.session_state["report_docx_bytes"] = client.export_report_docx(payload)
                except APIClientError as exc:
                    st.error(exc.message)
            if st.session_state.get("report_docx_bytes") is not None:
                st.download_button(
                    label="下载 .docx 文件 ↑",
                    data=st.session_state["report_docx_bytes"],
                    file_name=f"ledgerguard_report_batch_{batch_id}.docx",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    width="stretch",
                    key="dl_docx_btn",
                )
    with a3:
        if ai_report is not None:
            st.download_button(
                label="导出 Markdown (.md)",
                data=str(ai_report.get("report_markdown", "")).encode("utf-8"),
                file_name=f"ledgerguard_report_batch_{batch_id}.md",
                mime="text/markdown",
                width="stretch",
            )

    if ai_report is None:
        st.info("点击「出具专项内部审计报告」后，左栏展示正式内部审计报告，右栏按程序分类展示支持性审计证据索引。")
    else:
        rep_left, rep_right = st.columns([1.62, 1], gap="large")
        with rep_left:
            _render_audit_report_paper(ai_report, batch_id, alerts_all)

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
            "上传银行对账单（.csv / .xlsx）",
            type=["csv", "xlsx"],
            key="bank_csv_uploader",
        )
        st.download_button(
            label="下载标准表头模板 (.xlsx)",
            data=build_bank_template_xlsx_bytes(),
            file_name="ledgerguard_bank_template.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="dl_bank_tpl",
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
