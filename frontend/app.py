"""LedgerGuard v2.1 财务审计工作台（极简纯白 SaaS + 真实数据架构 + 单一导航）。"""

from __future__ import annotations

import csv
import html
import io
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
    calculate_risk_exposure,
    estimate_alert_amount,
    extract_alert_row_numbers,
    extract_alert_voucher_ids,
    is_low_amount_denoised_candidate,
)
from frontend.styles import (
    get_custom_css,
    get_rule_meta,
    render_alert_card,
    render_empty_state,
    render_evidence_card,
    render_kpi_card,
    render_priority_risk_card,
)

st.set_page_config(
    page_title="LedgerGuard 账本守卫 · 财务审计工作台",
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


def _format_ref_texts(vouchers: list[str], rows: list[int]) -> tuple[str, str]:
    v_txt = "、".join(vouchers) if vouchers else "—"
    r_txt = "、".join(f"第{r}行" for r in rows) if rows else "—"
    return v_txt, r_txt


_init_session_state()

# ==============================================================================
# 左侧控制栏（严禁重复页面导航！专职：1.数据接入 2.规则参数 3.部门筛选）
# ==============================================================================
with st.sidebar:
    st.markdown(
        """
        <div class="lg-brand">
            <span class="lg-brand-mark">LG</span>
            <div>
                <div class="lg-brand-name">LedgerGuard</div>
                <div class="lg-brand-sub">财务审计风控工作台 · v3.4</div>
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

    # 1. 数据接入区
    st.divider()
    st.markdown("**1. 数据接入**")
    uploaded_file = st.file_uploader(
        "拖拽或选择报销流水 CSV",
        type=["csv"],
        label_visibility="collapsed",
    )

    # 2. 审计规则与重要性参数区（默认折叠，保持左侧栏极致清爽）
    with st.expander("审计规则与重要性参数", expanded=False):
        split_window_days = st.slider(
            "拆单滑动窗口（天）",
            min_value=1,
            max_value=7,
            value=3,
            help="1 天为同日拆单；3 天为连续 3 天内跨日拆单",
        )
        materiality_threshold = st.number_input(
            "重要性水平门槛（元）",
            min_value=0,
            max_value=100000,
            value=500,
            step=100,
            help="低于此金额的统计小尖峰与周末小额支出将被降噪过滤",
        )
        enable_timing_rules = st.checkbox("非工作日 / 期末突击检测", value=True)
        enable_keyword_rules = st.checkbox("摘要敏感词红旗检测", value=True)
        enable_v32_precision = st.checkbox(
            "启用 v3.2 高精度模式（实体归一化 + 对数 IQR + 小样本保护）",
            value=True,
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

    if st.button("开始审计排查", type="primary", use_container_width=True, disabled=not backend_online):
        if uploaded_file is None:
            st.warning("请先上传 `.csv` 文件，或点击下方「一键体验演示账单」。")
        else:
            try:
                with st.spinner("正在执行清洗、审计与落库..."):
                    _run_audit_upload(client, uploaded_file.name, uploaded_file.getvalue(), current_params)
            except APIClientError as exc:
                st.error(exc.message)

    if st.button("一键体验演示账单", type="secondary", use_container_width=True, disabled=not backend_online):
        try:
            demo_name, demo_bytes = get_demo_csv_bytes()
            with st.spinner("正在按当前参数排查演示账单..."):
                _run_audit_upload(client, demo_name, demo_bytes, current_params)
        except APIClientError as exc:
            st.error(exc.message)

    if params_dirty:
        st.info("参数已调整，点击下方或右上角「按新参数重跑」生效。")
        if st.button("按新参数重跑当前账单", type="primary", use_container_width=True, disabled=not backend_online):
            try:
                with st.spinner("正在按新参数重跑审计..."):
                    _run_audit_upload(
                        client,
                        st.session_state["last_file_name"],
                        st.session_state["last_file_bytes"],
                        current_params,
                    )
            except APIClientError as exc:
                st.error(exc.message)

    with st.expander("加载历史批次（batch_id）", expanded=False):
        history_batch_id = st.number_input("批次号", min_value=1, step=1, value=1)
        if st.button("加载历史批次", type="secondary", use_container_width=True, disabled=not backend_online):
            try:
                with st.spinner(f"正在查询批次 #{int(history_batch_id)}..."):
                    summary_res = client.get_batch_summary(int(history_batch_id))
                    alerts_res = client.get_batch_alerts(int(history_batch_id))
                    expenses_res = client.get_batch_expenses(int(history_batch_id))
                    _apply_history_result(int(history_batch_id), summary_res, alerts_res, expenses_res)
            except APIClientError as exc:
                st.error(exc.message)

    # 3. 部门筛选器
    all_depts = [
        str(d.get("department", ""))
        for d in st.session_state["departments"]
        if d.get("department")
    ]
    selected_depts: list[str] = all_depts
    if all_depts:
        st.divider()
        st.markdown("**3. 部门筛选**")
        selected_depts = st.multiselect(
            "选择要查看的部门",
            options=all_depts,
            default=all_depts,
            label_visibility="collapsed",
        )

# ==============================================================================
# 主工作区（顶部 Tab 作为唯一视图导航）
# ==============================================================================
if st.session_state["batch_id"] is None:
    st.markdown(render_empty_state(), unsafe_allow_html=True)
    st.stop()

batch_id: int = st.session_state["batch_id"]
source_mode: str = st.session_state["source_mode"] or "upload"
meta: dict[str, Any] = st.session_state["upload_meta"]
alerts_all: list[dict[str, Any]] = st.session_state["alerts"]
dirty_records: list[dict[str, Any]] = st.session_state["dirty_records"]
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
top_risks: list[dict[str, Any]] = metrics["top_priority_risks"]

total_rows = meta.get("total_rows")
clean_rows = int(meta.get("clean_rows") or len(expenses_all))
dirty_rows = meta.get("dirty_rows")
clean_rate = (clean_rows / total_rows * 100.0) if (total_rows and total_rows > 0) else None

# 主区页头（干干净净只留主标题与高频操作：导出底稿 + AI 简报/重跑）
head_left, head_wp, head_right = st.columns([2.5, 1.25, 1.25], gap="small")
with head_left:
    st.markdown(
        f'<div class="lg-page-title" style="margin-bottom:0.4rem;">审计工作台 · 批次 #{batch_id}</div>',
        unsafe_allow_html=True,
    )
with head_wp:
    if backend_online and st.session_state["workpaper_bytes"] is None:
        try:
            st.session_state["workpaper_bytes"] = client.download_batch_workpaper(batch_id)
        except APIClientError:
            st.session_state["workpaper_bytes"] = None
    wp_bytes: bytes | None = st.session_state["workpaper_bytes"]
    if wp_bytes is not None:
        st.download_button(
            label="导出 Excel 底稿 (.xlsx)",
            data=wp_bytes,
            file_name=f"ledger_guard_batch_{batch_id}_workpaper.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="top_dl_workpaper",
        )
    else:
        st.button(
            "导出 Excel 底稿 (.xlsx)",
            type="secondary",
            use_container_width=True,
            disabled=True,
            key="top_dl_workpaper_disabled",
        )
with head_right:
    if params_dirty:
        if st.button("按新参数重跑审计", type="primary", use_container_width=True, key="top_rerun"):
            try:
                with st.spinner("正在按新参数重跑审计..."):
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
        if st.button("生成 AI 风险简报", type="primary", use_container_width=True, key="top_gen_ai"):
            try:
                with st.spinner("正在调用大模型生成可溯源简报..."):
                    st.session_state["ai_report"] = client.generate_batch_report(batch_id)
                st.success("简报已生成，请切换至「AI 风险简报」页签查看。")
            except APIClientError as exc:
                st.warning(exc.message)

# 顶部 4 项无框极简指标（去边框、去彩点、去冗余小字）
k1, k2, k3, k4 = st.columns(4, gap="medium")
with k1:
    st.markdown(
        render_kpi_card(
            "合法报销总额",
            f"¥{metrics['total_amount']:,.2f}",
            "",
            accent_color="#1A56FF",
        ),
        unsafe_allow_html=True,
    )
with k2:
    has_high = metrics["high_alert_count"] > 0
    exp_color = "#E11D48" if has_high else ("#D97706" if metrics["risk_amount"] > 0 else "#059669")
    st.markdown(
        render_kpi_card(
            "涉险金额（去重）",
            f"¥{metrics['risk_amount']:,.2f}",
            "",
            accent_color=exp_color,
            value_color=exp_color if metrics["risk_amount"] > 0 else "#0F172A",
        ),
        unsafe_allow_html=True,
    )
with k3:
    alert_color = "#E11D48" if has_high else ("#D97706" if relevant_alerts else "#059669")
    st.markdown(
        render_kpi_card(
            "命中风险告警",
            f"{len(relevant_alerts)} 项",
            "",
            accent_color=alert_color,
            value_color=alert_color if relevant_alerts else "#059669",
        ),
        unsafe_allow_html=True,
    )
with k4:
    d_val = f"{dirty_rows} 条" if (dirty_rows is not None and clean_rate is not None) else "—"
    d_col = "#059669" if dirty_rows == 0 else ("#D97706" if dirty_rows else "#64748B")
    st.markdown(
        render_kpi_card("脏数据隔离", d_val, "", accent_color=d_col, show_divider=False),
        unsafe_allow_html=True,
    )

st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)

# 唯一视图导航：5 个清晰标签页
tab_overview, tab_drilldown, tab_raw, tab_ai, tab_recon = st.tabs(
    ["分析总览", "风险明细与脏数据", "原始流水核查", "AI 风险简报", "银企对账"]
)

# ==============================================================================
# Tab 1: 分析总览（每行最多 2 栏，大留白、强焦点）
# ==============================================================================
with tab_overview:
    st.markdown("<div style='height:0.6rem;'></div>", unsafe_allow_html=True)

    # 第一视觉焦点（2 宽栏）：部门合规 vs 涉险柱图 + 5 类规则命中分布
    row1_left, row1_right = st.columns([1.4, 1], gap="large")
    with row1_left:
        st.markdown(
            """
            <div class="lg-widget-head">
                <span class="lg-widget-title">各部门合规 vs. 涉险金额</span>
                <span class="lg-widget-sub"><span style="color:#1A56FF;">■</span> 合规 &nbsp;&nbsp;<span style="color:#E11D48;">■</span> 涉险（去重）</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_department_bar_chart(dept_breakdown),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    with row1_right:
        st.markdown(
            f"""
            <div class="lg-widget-head">
                <span class="lg-widget-title">风险规则命中分布</span>
                <span class="lg-widget-sub">共 {len(relevant_alerts)} 项</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_alert_rule_bar_chart(relevant_alerts),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)

    # 第二视觉焦点（2 宽栏）：按日期时间走势图 + 高危待查优先队列 Top 3
    row2_left, row2_right = st.columns([1.4, 1], gap="large")
    with row2_left:
        st.markdown(
            """
            <div class="lg-widget-head">
                <span class="lg-widget-title">按日期报销与涉险走势</span>
                <span class="lg-widget-sub"><span style="color:#1A56FF;">—</span> 当日总额 &nbsp;&nbsp;<span style="color:#E11D48;">●</span> 涉险高点</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_daily_trend_chart(metrics["daily_trend"]),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    with row2_right:
        st.markdown(
            '<div class="lg-widget-head"><span class="lg-widget-title">高危待查优先队列 Top 3</span><span class="lg-widget-sub">按风险等级与金额</span></div>',
            unsafe_allow_html=True,
        )
        if not top_risks:
            st.success("当前批次无高危待查项。")
        else:
            for item in top_risks:
                v_txt, r_txt = _format_ref_texts(item["voucher_ids"], item["row_numbers"])
                st.markdown(
                    render_priority_risk_card(
                        rule_label=item["rule_label"],
                        severity=item["severity"],
                        department=item["department"],
                        vouchers_text=v_txt,
                        rows_text=r_txt,
                        amount_text=f"¥{item['amount']:,.2f}",
                        summary=item["summary"],
                    ),
                    unsafe_allow_html=True,
                )

    st.markdown('<div class="lg-panel-spacer"></div>', unsafe_allow_html=True)

    # 底部全宽表：各部门费用与风险汇总（绝不挤压列宽）
    st.markdown(
        '<div class="lg-widget-head"><span class="lg-widget-title">各部门费用与风险汇总</span><span class="lg-widget-sub">涉险金额按凭证去重核算</span></div>',
        unsafe_allow_html=True,
    )
    if dept_breakdown:
        grand_total = float(metrics["total_amount"]) if metrics["total_amount"] > 0 else 0.0
        table_rows = []
        for d in dept_breakdown:
            share = (float(d["total_amount"]) / grand_total * 100.0) if grand_total > 0 else 0.0
            table_rows.append(
                {
                    "部门": d["department"],
                    "合法笔数": d["expense_count"],
                    "合法总额": f"¥{d['total_amount']:,.2f}",
                    "涉险金额（去重）": f"¥{d['risk_amount']:,.2f}",
                    "告警数": d["alert_count"],
                    "总额占比": round(share, 1),
                }
            )
        st.dataframe(
            pd.DataFrame(table_rows),
            use_container_width=True,
            hide_index=True,
            column_config={
                "合法笔数": st.column_config.NumberColumn("合法笔数", format="%d 笔"),
                "告警数": st.column_config.NumberColumn("告警数", format="%d 项"),
                "总额占比": st.column_config.ProgressColumn("总额占比", format="%.1f%%", min_value=0, max_value=100),
            },
        )
    else:
        st.info("当前筛选条件下暂无部门数据。")

# ==============================================================================
# Tab 2: 风险明细与脏数据（复核进度条 + 强溯源卡片 + 复核处置表单 + 脏数据导出）
# ==============================================================================
with tab_drilldown:
    expense_by_voucher = {str(e.get("voucher_id", "")): e for e in expenses_all if e.get("voucher_id")}

    # 审计复核进度条
    total_rel = len(relevant_alerts)
    confirmed_cnt = sum(1 for a in relevant_alerts if a.get("review_status") == "CONFIRMED")
    false_pos_cnt = sum(1 for a in relevant_alerts if a.get("review_status") == "FALSE_POSITIVE")
    pending_cnt = total_rel - confirmed_cnt - false_pos_cnt
    reviewed_cnt = confirmed_cnt + false_pos_cnt
    review_ratio = (reviewed_cnt / total_rel) if total_rel > 0 else 1.0

    st.markdown(
        f'<div class="lg-widget-head" style="margin-top:0.35rem;margin-bottom:0.25rem;">'
        f'<span class="lg-widget-title">审计复核进度</span>'
        f'<span class="lg-widget-sub">已复核 {reviewed_cnt} / {total_rel} 项 ｜ '
        f'确认异常 {confirmed_cnt} ｜ 已核实误报 {false_pos_cnt} ｜ 待核查 {pending_cnt}</span>'
        f"</div>",
        unsafe_allow_html=True,
    )
    st.progress(review_ratio)

    f1, f2, f3 = st.columns([1.0, 1.0, 1.4])
    rule_options = ["全部规则"] + sorted(
        {get_rule_meta(str(a.get("rule_name", "")))[0] for a in relevant_alerts}
    )
    review_status_label_map = {
        "PENDING": "待核查",
        "CONFIRMED": "确认异常",
        "FALSE_POSITIVE": "已核实误报",
    }
    label_to_review_status = {v: k for k, v in review_status_label_map.items()}

    with f1:
        selected_rule_label = st.selectbox("按规则类型筛选", options=rule_options)
    with f2:
        selected_review_filter = st.selectbox(
            "按复核状态筛选",
            options=["全部状态", "待核查", "确认异常", "已核实误报"],
            key="review_status_filter",
        )
    with f3:
        keyword = st.text_input("按凭证号或摘要关键词搜索", placeholder="例如：V2026-0015、携程、无票").strip()

    filtered_alerts = []
    for alert in relevant_alerts:
        rule_label, severity = get_rule_meta(str(alert.get("rule_name", "")))
        if selected_rule_label != "全部规则" and rule_label != selected_rule_label:
            continue
        cur_rev_status = str(alert.get("review_status") or "PENDING")
        cur_rev_label = review_status_label_map.get(cur_rev_status, "待核查")
        if selected_review_filter != "全部状态" and cur_rev_label != selected_review_filter:
            continue
        vouchers = extract_alert_voucher_ids(alert)
        rows = extract_alert_row_numbers(alert)
        v_txt, r_txt = _format_ref_texts(vouchers, rows)
        if keyword:
            haystack = f"{alert.get('summary', '')} {v_txt} {alert.get('reviewer', '')} {alert.get('review_comment', '')}".lower()
            if keyword.lower() not in haystack:
                continue
        amt = estimate_alert_amount(alert, expense_by_voucher)
        filtered_alerts.append((alert, rule_label, severity, v_txt, r_txt, amt))

    st.caption(f"匹配 {len(filtered_alerts)} 项 / 共 {len(relevant_alerts)} 项风险告警")
    if not filtered_alerts:
        st.success("当前筛选条件下没有命中风险告警。")
    else:
        for alert, rule_label, severity, v_txt, r_txt, amt in filtered_alerts:
            alert_id = int(alert.get("id", 0))
            cur_status = str(alert.get("review_status") or "PENDING")
            cur_reviewer = str(alert.get("reviewer") or "")
            cur_comment = str(alert.get("review_comment") or "")
            cur_reviewed_at = str(alert.get("reviewed_at") or "")

            st.markdown(
                render_alert_card(
                    rule_label=rule_label,
                    severity=severity,
                    summary=str(alert.get("summary", "")),
                    vouchers_text=v_txt,
                    rows_text=r_txt,
                    amount_text=f"¥{amt:,.2f}" if amt > 0 else "",
                    review_status=cur_status,
                    reviewer=cur_reviewer,
                    review_comment=cur_comment,
                    reviewed_at=cur_reviewed_at,
                ),
                unsafe_allow_html=True,
            )

            col_rev_exp, col_json_exp = st.columns([1.4, 1.0])
            with col_rev_exp:
                with st.expander("复核处置", expanded=False):
                    status_choices = ["待核查", "确认异常", "已核实误报"]
                    default_idx = status_choices.index(review_status_label_map.get(cur_status, "待核查"))
                    with st.form(key=f"review_form_{alert_id}"):
                        rf_c1, rf_c2 = st.columns([1, 1])
                        with rf_c1:
                            new_status_label = st.selectbox(
                                "处置结论",
                                options=status_choices,
                                index=default_idx,
                                key=f"rev_status_{alert_id}",
                            )
                        with rf_c2:
                            new_reviewer = st.text_input(
                                "复核人",
                                value=cur_reviewer,
                                placeholder="例如：王审计",
                                key=f"rev_person_{alert_id}",
                            )
                        new_comment = st.text_input(
                            "核查说明",
                            value=cur_comment,
                            placeholder="例如：已核对原始发票与审批邮件，确认属实",
                            key=f"rev_comment_{alert_id}",
                        )
                        submitted = st.form_submit_button(
                            "保存复核",
                            type="primary",
                            disabled=not backend_online,
                        )
                        if submitted:
                            try:
                                updated_alert = client.update_alert_review(
                                    alert_id=alert_id,
                                    review_status=label_to_review_status[new_status_label],
                                    reviewer=new_reviewer.strip(),
                                    review_comment=new_comment.strip(),
                                )
                                st.session_state["alerts"] = [
                                    updated_alert if int(a.get("id", -1)) == alert_id else a
                                    for a in st.session_state["alerts"]
                                ]
                                st.session_state["workpaper_bytes"] = None
                                st.rerun()
                            except APIClientError as exc:
                                st.error(exc.message)
            with col_json_exp:
                with st.expander("查看结构化告警明细", expanded=False):
                    st.json(alert.get("details", {}))

    st.divider()
    d_head, d_btn = st.columns([3.2, 1.1])
    with d_head:
        st.markdown(
            f'<div class="lg-widget-title">隔离的脏数据明细（{len(dirty_records)} 条）</div>',
            unsafe_allow_html=True,
        )
    if source_mode == "history":
        st.info("当前为历史批次追溯模式，不包含本次上传瞬间的脏数据明细。")
    elif not dirty_records:
        st.success("本批次所有记录均通过数据体检，无脏数据被隔离。")
    else:
        with d_btn:
            st.download_button(
                label="导出脏数据 CSV ↑",
                data=_dirty_records_to_csv_bytes(dirty_records),
                file_name=f"dirty_records_batch_{batch_id}.csv",
                mime="text/csv",
                use_container_width=True,
            )
        dirty_df = pd.DataFrame(
            [
                {
                    "原始行号": item.get("row_number"),
                    "凭证号": item.get("voucher_id"),
                    "拦截原因": "；".join(str(r) for r in item.get("reasons", [])),
                }
                for item in dirty_records
            ]
        )
        st.dataframe(dirty_df, use_container_width=True, hide_index=True)

# ==============================================================================
# Tab 3: 原始流水核查（统一语义色：绿=合规正常、红/琥珀=命中规则、灰=已降噪）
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
                options=["全部", "仅风险命中", "仅已降噪", "仅合规正常"],
                key="raw_status",
            )
        with r3:
            raw_kw = st.text_input("搜索凭证 / 供应商 / 备注", placeholder="例如：V2026-0015、携程", key="raw_kw").strip()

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
                status_text = f"命中：{' / '.join(labels)}"
            elif is_low_amount_denoised_candidate(e, applied_mat, applied_timing):
                sev = "denoised"
                status_text = f"已降噪（< ¥{applied_mat}）"
            else:
                sev = "clean"
                status_text = "合规正常"

            if status_filter == "仅风险命中" and sev not in ("high", "medium"):
                continue
            if status_filter == "仅已降噪" and sev != "denoised":
                continue
            if status_filter == "仅合规正常" and sev != "clean":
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
                    use_container_width=True,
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
            st.dataframe(styled_df, use_container_width=True, hide_index=True, height=460)
        else:
            st.warning("当前筛选条件下没有匹配的原始流水。")

# ==============================================================================
# Tab 4: AI 风险简报（完整左右双栏核验台）
# ==============================================================================
with tab_ai:
    a1, a2 = st.columns([1.4, 3.6])
    with a1:
        if st.button("一键生成可溯源 AI 风险简报", type="primary", use_container_width=True, key="tab_gen_ai"):
            try:
                with st.spinner("正在汇总确定性证据并调用大模型撰写管理层简报..."):
                    st.session_state["ai_report"] = client.generate_batch_report(batch_id)
            except APIClientError as exc:
                if exc.status_code == 503:
                    st.warning(
                        f"**尚未配置大模型 API Key（HTTP 503）**\n\n{exc.message}\n\n"
                        "配置完成后重启后端 `uvicorn src.api:app --reload` 即可使用。"
                    )
                elif exc.status_code == 502:
                    st.error(f"**上游大模型服务异常（HTTP 502）**\n\n{exc.message}")
                else:
                    st.error(exc.message)

    ai_report: dict[str, Any] | None = st.session_state["ai_report"]
    with a2:
        if ai_report is not None:
            st.download_button(
                label="下载简报 (.md) ↑",
                data=str(ai_report.get("report_markdown", "")).encode("utf-8"),
                file_name=f"ledgerguard_report_batch_{batch_id}.md",
                mime="text/markdown",
            )

    if ai_report is None:
        st.info("点击「一键生成可溯源 AI 风险简报」后，左栏展示管理层中文简报，右栏固定展示后端确定性提取的凭证号与行号证据核验卡片。")
    else:
        rep_left, rep_right = st.columns([1.45, 1])
        with rep_left:
            model_name = html.escape(str(ai_report.get("model", "unknown")))
            gen_time = html.escape(str(ai_report.get("generated_at", "")))
            st.markdown(
                f"""
                <div class="lg-report-box">
                    <div class="lg-report-meta">模型：{model_name} &nbsp;·&nbsp; 生成时间：{gen_time} &nbsp;·&nbsp; 批次 #{batch_id}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            verification = ai_report.get("verification")
            if isinstance(verification, dict):
                v_status = str(verification.get("status", "PASSED"))
                v_cnt = int(verification.get("checked_vouchers_count", 0))
                r_cnt = int(verification.get("checked_rows_count", 0))
                a_cnt = int(verification.get("checked_amounts_count", 0))
                stats_txt = f"已核对 {v_cnt} 个凭证号 · {r_cnt} 个行号 · {a_cnt} 处金额"

                if v_status == "PASSED":
                    st.markdown(
                        f'<div style="margin-bottom:0.75rem;padding:0.65rem 0.9rem;border-radius:8px;'
                        f'background:#ECFDF5;border:1px solid #A7F3D0;color:#059669;font-size:0.84rem;font-weight:600;">'
                        f'确定性事实核验通过 &nbsp;·&nbsp; <span style="font-weight:500;">{html.escape(stats_txt)}，零幻觉</span></div>',
                        unsafe_allow_html=True,
                    )
                elif v_status == "CORRECTED":
                    st.markdown(
                        f'<div style="margin-bottom:0.55rem;padding:0.65rem 0.9rem;border-radius:8px;'
                        f'background:#FFFBEB;border:1px solid #FDE68A;color:#D97706;font-size:0.84rem;font-weight:600;">'
                        f'护栏已拦截初稿幻觉并自动纠偏通过 &nbsp;·&nbsp; <span style="font-weight:500;">{html.escape(stats_txt)}</span></div>',
                        unsafe_allow_html=True,
                    )
                    init_issues = verification.get("initial_issues") or []
                    if init_issues:
                        with st.expander(f"查看初稿被拦截的 {len(init_issues)} 项幻觉详情", expanded=False):
                            for iss in init_issues:
                                st.markdown(f"- {html.escape(str(iss))}")
                elif v_status == "FLAGGED":
                    cur_issues = verification.get("issues") or []
                    items_html = "".join(
                        f"<li>{html.escape(str(iss))}</li>" for iss in cur_issues
                    )
                    st.markdown(
                        f'<div style="margin-bottom:0.75rem;padding:0.75rem 0.95rem;border-radius:8px;'
                        f'background:#FFF1F2;border:1px solid #FECDD3;color:#E11D48;font-size:0.84rem;">'
                        f'<div style="font-weight:700;margin-bottom:0.35rem;">发现未在账本中核实的表述，请人工复核</div>'
                        f'<ul style="margin:0;padding-left:1.2rem;line-height:1.55;">{items_html}</ul></div>',
                        unsafe_allow_html=True,
                    )

            st.markdown(str(ai_report.get("report_markdown", "")))

        with rep_right:
            st.markdown('<div class="lg-widget-title" style="margin-bottom:0.5rem;">确定性溯源证据核验清单</div>', unsafe_allow_html=True)
            evidence_refs = ai_report.get("evidence_refs", [])
            if not evidence_refs:
                st.success("本批次无异常告警，证据清单为空。")
            else:
                for ref in evidence_refs:
                    rule_label, _ = get_rule_meta(str(ref.get("rule_name", "")))
                    v_txt, r_txt = _format_ref_texts(
                        [str(v) for v in ref.get("voucher_ids", [])],
                        [int(r) for r in ref.get("row_numbers", [])],
                    )
                    st.markdown(
                        render_evidence_card(
                            rule_label=rule_label,
                            summary=str(ref.get("summary", "")),
                            vouchers_text=v_txt,
                            rows_text=r_txt,
                        ),
                        unsafe_allow_html=True,
                    )

# ==============================================================================
# Tab 5: 银企对账（多表交叉印证：凭证号强匹配 + T+N 容差 1 对 1 核销）
# ==============================================================================
with tab_recon:
    st.markdown("<div style='height:0.5rem;'></div>", unsafe_allow_html=True)

    # 若加载的是历史批次且尚未缓存对账结果，尝试静默拉取已落库记录
    if st.session_state["reconciliation"] is None and source_mode == "history" and backend_online:
        try:
            st.session_state["reconciliation"] = client.get_batch_reconciliation(batch_id)
        except APIClientError:
            pass

    rc1, rc2, rc3, rc4 = st.columns([1.7, 0.85, 1.15, 1.5], gap="medium")
    with rc1:
        bank_file = st.file_uploader(
            "上传银行对账单 CSV",
            type=["csv"],
            key="bank_csv_uploader",
        )
    with rc2:
        tolerance_days = st.number_input(
            "清算容差（天）",
            min_value=0,
            max_value=15,
            value=3,
            step=1,
            key="bank_tolerance_days",
        )
    with rc3:
        st.markdown("<div style='height:1.72rem;'></div>", unsafe_allow_html=True)
        run_recon_btn = st.button(
            "开始银企对账",
            type="primary",
            use_container_width=True,
            disabled=not backend_online,
            key="btn_run_recon",
        )
    with rc4:
        st.markdown("<div style='height:1.72rem;'></div>", unsafe_allow_html=True)
        demo_recon_btn = st.button(
            "一键载入演示银行流水",
            type="secondary",
            use_container_width=True,
            disabled=not backend_online,
            key="btn_demo_recon",
        )

    opt_c1, opt_c2, _ = st.columns([1.4, 1.1, 2.5], gap="medium")
    with opt_c1:
        st.markdown("<div style='height:1.68rem;'></div>", unsafe_allow_html=True)
        enable_consolidated = st.checkbox(
            "启用 N 对 1 合并付款核销",
            value=True,
            key="bank_enable_consolidated",
        )
    with opt_c2:
        fee_tolerance_yuan = st.number_input(
            "允许小额手续费尾差（元）",
            min_value=0.0,
            max_value=50.0,
            value=5.0,
            step=1.0,
            format="%.2f",
            key="bank_fee_tolerance_yuan",
        )

    if run_recon_btn:
        if bank_file is None:
            st.warning("请先上传银行对账单 `.csv` 文件，或点击「一键载入演示银行流水」。")
        else:
            try:
                with st.spinner("正在执行 4 轮分层银企核销与恒等式校验..."):
                    st.session_state["reconciliation"] = client.upload_bank_reconciliation(
                        batch_id=batch_id,
                        filename=bank_file.name,
                        file_bytes=bank_file.getvalue(),
                        date_tolerance_days=int(tolerance_days),
                        enable_consolidated_matching=bool(enable_consolidated),
                        fee_tolerance_yuan=f"{fee_tolerance_yuan:.2f}",
                        enable_fuzzy_counterparty=bool(enable_consolidated),
                    )
                    st.session_state["workpaper_bytes"] = None
            except APIClientError as exc:
                st.error(exc.message)

    if demo_recon_btn:
        try:
            demo_bank_name, demo_bank_bytes = get_demo_bank_csv_bytes()
            with st.spinner("正在载入配套演示银行流水并执行银企对账..."):
                st.session_state["reconciliation"] = client.upload_bank_reconciliation(
                    batch_id=batch_id,
                    filename=demo_bank_name,
                    file_bytes=demo_bank_bytes,
                    date_tolerance_days=int(tolerance_days),
                    enable_consolidated_matching=bool(enable_consolidated),
                    fee_tolerance_yuan=f"{fee_tolerance_yuan:.2f}",
                    enable_fuzzy_counterparty=bool(enable_consolidated),
                )
                st.session_state["workpaper_bytes"] = None
        except APIClientError as exc:
            st.error(exc.message)

    recon_data: dict[str, Any] | None = st.session_state["reconciliation"]
    if recon_data is None:
        st.info("上传外部银行对账单 CSV 或点击「一键载入演示银行流水」，即可与当前批次账面报销进行 1 对 1 交叉核销。")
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

        st.markdown("<div style='height:0.6rem;'></div>", unsafe_allow_html=True)
        rk1, rk2, rk3, rk4 = st.columns(4, gap="medium")
        with rk1:
            st.markdown(
                render_kpi_card("账面报销总额", f"¥{book_total_dec:,.2f}", "", accent_color="#1A56FF"),
                unsafe_allow_html=True,
            )
        with rk2:
            st.markdown(
                render_kpi_card("银行实付总额", f"¥{bank_total_dec:,.2f}", "", accent_color="#0F172A"),
                unsafe_allow_html=True,
            )
        with rk3:
            rate_color = "#059669" if match_rate >= 95.0 else ("#D97706" if match_rate >= 80.0 else "#E11D48")
            st.markdown(
                render_kpi_card(
                    "勾稽一致率",
                    f"{match_rate:.1f}%",
                    "",
                    accent_color=rate_color,
                    value_color=rate_color,
                ),
                unsafe_allow_html=True,
            )
        with rk4:
            diff_color = "#E11D48" if (mismatch_cnt > 0 or book_only_cnt > 0) else ("#D97706" if bank_only_cnt > 0 else "#059669")
            st.markdown(
                render_kpi_card(
                    "差异总项数",
                    f"{diff_total_cnt} 项",
                    "",
                    accent_color=diff_color,
                    value_color=diff_color,
                    show_divider=False,
                ),
                unsafe_allow_html=True,
            )

        balance_text = "恒等式平衡校验通过" if r_sum.get("is_balanced") else "恒等式异常"
        st.caption(
            f"勾稽笔数：{matched_cnt} 笔 ｜ 金额不符：{mismatch_cnt} 项 ｜ 有账无银：{book_only_cnt} 项 ｜ "
            f"有银无账：{bank_only_cnt} 项 ｜ 账银净差额：¥{net_diff_dec:,.2f} ｜ {balance_text}"
        )

        st.markdown("<div style='height:0.4rem;'></div>", unsafe_allow_html=True)
        status_label_map = {
            "MATCHED": "完全勾稽",
            "AMOUNT_MISMATCH": "金额不符",
            "BOOK_ONLY": "有账无银",
            "BANK_ONLY": "有银无账",
        }
        rf1, rf2 = st.columns([1.2, 2.0])
        with rf1:
            recon_filter = st.selectbox(
                "按对账状态筛选",
                options=["全部", "仅看差异", "金额不符", "有账无银", "有银无账", "完全勾稽"],
                index=1 if diff_total_cnt > 0 else 0,
                key="recon_status_filter",
            )
        with rf2:
            recon_kw = st.text_input(
                "搜索凭证号 / 银行流水号 / 对手方",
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
            if recon_filter in ("金额不符", "有账无银", "有银无账", "完全勾稽") and st_label != recon_filter:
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
                    "对手方": party,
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
                use_container_width=True,
                hide_index=True,
                height=460,
                column_config={
                    "对账状态": st.column_config.TextColumn("对账状态", width="small"),
                    "凭证号": st.column_config.TextColumn("凭证号", width="medium"),
                    "银行流水号": st.column_config.TextColumn("银行流水号", width="medium"),
                    "日期（账/银）": st.column_config.TextColumn("日期（账/银）", width="medium"),
                    "对手方": st.column_config.TextColumn("对手方", width="medium"),
                    "核对说明": st.column_config.TextColumn("核对说明", width="large"),
                },
            )
        else:
            st.success("当前筛选条件下无对应记录。")
