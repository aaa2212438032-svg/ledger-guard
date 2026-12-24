"""LedgerGuard v0.5 旗舰版 Streamlit 审计风控大屏（前后端分离工作台）。"""

from __future__ import annotations

import csv
import io
import os
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

# 确保通过 `streamlit run frontend/app.py` 直接启动时也能导入 frontend 包
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from frontend.api_client import APIClientError, DEFAULT_API_URL, LedgerGuardAPIClient
from frontend.charts import build_alert_rule_bar_chart, build_department_bar_chart
from frontend.demo_data import get_demo_csv_bytes
from frontend.styles import (
    get_custom_css,
    get_rule_meta,
    render_alert_card,
    render_empty_state,
    render_evidence_card,
    render_kpi_card,
)

st.set_page_config(
    page_title="LedgerGuard 账本守卫 · 财务审计风控台",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)
st.markdown(get_custom_css(), unsafe_allow_html=True)


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "api_url": os.getenv("LEDGER_GUARD_API_URL", DEFAULT_API_URL),
        "batch_id": None,
        "source_mode": None,  # "upload" | "history"
        "upload_meta": {},
        "departments": [],
        "alerts": [],
        "dirty_records": [],
        "ai_report": None,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _apply_upload_result(
    upload_res: dict[str, Any],
    summary_res: dict[str, Any],
) -> None:
    st.session_state["batch_id"] = upload_res["batch_id"]
    st.session_state["source_mode"] = "upload"
    st.session_state["upload_meta"] = {
        "source_file": upload_res.get("source_file", "uploaded.csv"),
        "total_rows": int(upload_res.get("total_rows", 0)),
        "clean_rows": int(upload_res.get("clean_rows", 0)),
        "dirty_rows": int(upload_res.get("dirty_rows", 0)),
        "alert_count": int(upload_res.get("alert_count", 0)),
    }
    st.session_state["departments"] = summary_res.get("departments", [])
    st.session_state["alerts"] = upload_res.get("alerts", [])
    st.session_state["dirty_records"] = upload_res.get("dirty_records", [])
    # 切换新批次时自动清空旧报告，防张冠李戴
    st.session_state["ai_report"] = None


def _apply_history_result(
    batch_id: int,
    summary_res: dict[str, Any],
    alerts_res: dict[str, Any],
) -> None:
    departments = summary_res.get("departments", [])
    alerts = alerts_res.get("alerts", [])
    clean_total = sum(int(d.get("expense_count", 0)) for d in departments)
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
    st.session_state["ai_report"] = None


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


def _extract_ref_texts(details: dict[str, Any]) -> tuple[str, str]:
    if isinstance(details.get("voucher_ids"), list):
        vouchers = "、".join(str(v) for v in details["voucher_ids"])
    elif details.get("voucher_id"):
        vouchers = str(details["voucher_id"])
    else:
        vouchers = "—"

    if isinstance(details.get("row_numbers"), list):
        rows = "、".join(f"第{r}行" for r in details["row_numbers"])
    elif details.get("row_number") is not None:
        rows = f"第{details['row_number']}行"
    else:
        rows = "—"
    return vouchers, rows


def _compute_health_badge(alerts: list[dict[str, Any]], clean_rate: float | None) -> tuple[str, str]:
    has_high = any(get_rule_meta(str(a.get("rule_name", "")))[1] == "high" for a in alerts)
    if has_high:
        return "🚨 高危预警", "lg-badge-high"
    if alerts or (clean_rate is not None and clean_rate < 100.0):
        return "⚠️ 存在风险", "lg-badge-medium"
    return "🛡️ 账本健康", "lg-badge-clean"


_init_session_state()

# ==============================================================================
# 左侧控制栏
# ==============================================================================
with st.sidebar:
    st.markdown(
        """
        <div style="padding: 0.4rem 0 0.8rem 0;">
            <div style="font-size: 1.28rem; font-weight: 800; color: #F8FAFC; letter-spacing: 0.02em;">
                🛡️ LedgerGuard
            </div>
            <div style="font-size: 0.78rem; color: #7DD3FC; margin-top: 0.15rem;">
                账本守卫 · 财务审计风控工作台 v0.5
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    api_url_input = st.text_input(
        "后端 API 地址",
        value=st.session_state["api_url"],
        help="默认为本地 FastAPI 服务地址",
    ).strip()
    st.session_state["api_url"] = api_url_input or DEFAULT_API_URL
    client = LedgerGuardAPIClient(base_url=st.session_state["api_url"])

    try:
        health = client.check_health()
        version = health.get("version", "unknown")
        st.markdown(
            f'<div style="margin-bottom:0.8rem;"><span class="lg-badge lg-badge-clean">● 后端在线 · v{version}</span></div>',
            unsafe_allow_html=True,
        )
        backend_online = True
    except APIClientError:
        st.markdown(
            '<div style="margin-bottom:0.4rem;"><span class="lg-badge lg-badge-high">● 后端离线</span></div>',
            unsafe_allow_html=True,
        )
        st.caption("请在终端启动：\n`uvicorn src.api:app --reload`")
        backend_online = False

    st.divider()
    st.markdown("##### 📥 数据接入区")
    uploaded_file = st.file_uploader(
        "拖拽或选择报销流水 CSV",
        type=["csv"],
        label_visibility="collapsed",
    )

    if st.button("🚀 开始审计排查", type="primary", use_container_width=True, disabled=not backend_online):
        if uploaded_file is None:
            st.warning("请先选择一个 `.csv` 文件，或点击下方「一键体验演示账单」。")
        else:
            try:
                with st.spinner("正在通过 API 清洗、排查并落库..."):
                    upload_res = client.upload_audit_csv(uploaded_file.name, uploaded_file.getvalue())
                    summary_res = client.get_batch_summary(upload_res["batch_id"])
                    _apply_upload_result(upload_res, summary_res)
                st.success(f"排查完成！批次号 batch_id = {upload_res['batch_id']}")
            except APIClientError as exc:
                st.error(exc.message)

    if st.button("⚡ 一键体验演示账单", use_container_width=True, disabled=not backend_online):
        try:
            demo_name, demo_bytes = get_demo_csv_bytes()
            with st.spinner("正在上传演示账单并执行全套审计规则..."):
                upload_res = client.upload_audit_csv(demo_name, demo_bytes)
                summary_res = client.get_batch_summary(upload_res["batch_id"])
                _apply_upload_result(upload_res, summary_res)
            st.success(f"演示账单已加载（batch_id = {upload_res['batch_id']}）")
        except APIClientError as exc:
            st.error(exc.message)

    st.divider()
    st.markdown("##### 🗂️ 历史追溯区")
    history_batch_id = st.number_input("输入批次号 batch_id", min_value=1, step=1, value=1)
    if st.button("📂 加载历史批次", use_container_width=True, disabled=not backend_online):
        try:
            with st.spinner(f"正在查询批次 #{int(history_batch_id)}..."):
                summary_res = client.get_batch_summary(int(history_batch_id))
                alerts_res = client.get_batch_alerts(int(history_batch_id))
                _apply_history_result(int(history_batch_id), summary_res, alerts_res)
            st.success(f"已加载历史批次 #{int(history_batch_id)}")
        except APIClientError as exc:
            st.error(exc.message)

    # 动态部门筛选器
    all_depts = [str(d.get("department", "")) for d in st.session_state["departments"] if d.get("department")]
    selected_depts: list[str] = all_depts
    if all_depts:
        st.divider()
        st.markdown("##### 🔎 动态筛选")
        selected_depts = st.multiselect(
            "按部门筛选（联动图表与明细表）",
            options=all_depts,
            default=all_depts,
        )

# ==============================================================================
# 主屏内容
# ==============================================================================
if st.session_state["batch_id"] is None:
    st.markdown(render_empty_state(), unsafe_allow_html=True)
    st.stop()

batch_id: int = st.session_state["batch_id"]
source_mode: str = st.session_state["source_mode"] or "upload"
meta: dict[str, Any] = st.session_state["upload_meta"]
departments_all: list[dict[str, Any]] = st.session_state["departments"]
alerts_all: list[dict[str, Any]] = st.session_state["alerts"]
dirty_records: list[dict[str, Any]] = st.session_state["dirty_records"]

departments_filtered = [
    d for d in departments_all if str(d.get("department", "")) in selected_depts
]

total_rows = meta.get("total_rows")
clean_rows = int(meta.get("clean_rows") or 0)
dirty_rows = meta.get("dirty_rows")
clean_rate: float | None = None
if total_rows is not None and total_rows > 0:
    clean_rate = (clean_rows / total_rows) * 100.0

total_amount_dec = sum(
    (Decimal(str(d.get("total_amount", "0.00"))) for d in departments_filtered),
    start=Decimal("0.00"),
)
badge_text, badge_cls = _compute_health_badge(alerts_all, clean_rate)
mode_label = "实时上传排查" if source_mode == "upload" else "历史批次追溯"

# a) Hero 顶部状态栏
import html as _html

safe_file = _html.escape(str(meta.get("source_file", "—")))
st.markdown(
    f"""
    <div class="lg-hero">
        <div>
            <div class="lg-hero-title">审计工作台 · 批次 #{batch_id}</div>
            <div class="lg-hero-sub">来源：{safe_file} &nbsp;|&nbsp; 模式：{mode_label} &nbsp;|&nbsp; 数据来源：FastAPI REST API</div>
        </div>
        <div>
            <span class="lg-badge {badge_cls}" style="font-size:0.88rem; padding:0.4rem 0.95rem;">{badge_text}</span>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# b) 4 列定制 KPI 卡片
kpi1, kpi2, kpi3, kpi4 = st.columns(4)
with kpi1:
    total_display = str(total_rows) if total_rows is not None else "—"
    sub_text = f"合法入库 {clean_rows} 笔"
    st.markdown(render_kpi_card("总扫描行数", total_display, sub_text, "#38BDF8"), unsafe_allow_html=True)

with kpi2:
    st.markdown(
        render_kpi_card(
            "合法报销总额",
            f"¥{total_amount_dec:.2f}",
            f"涉及 {len(departments_filtered)} 个部门（精确到分）",
            "#0EA5E9",
        ),
        unsafe_allow_html=True,
    )

with kpi3:
    if dirty_rows is not None and clean_rate is not None:
        dirty_val = f"{dirty_rows} 条"
        dirty_sub = f"数据洁净率 {clean_rate:.1f}%"
        dirty_color = "#10B981" if dirty_rows == 0 else "#F59E0B"
    else:
        dirty_val = "—"
        dirty_sub = "历史模式不含脏数据明细"
        dirty_color = "#64748B"
    st.markdown(render_kpi_card("隔离脏数据", dirty_val, dirty_sub, dirty_color), unsafe_allow_html=True)

with kpi4:
    distinct_rules = len({str(a.get("rule_name", "")) for a in alerts_all})
    alert_color = "#10B981" if not alerts_all else "#F43F5E"
    st.markdown(
        render_kpi_card(
            "命中风险告警",
            f"{len(alerts_all)} 项",
            f"涉及 {distinct_rules} 类审计规则",
            alert_color,
        ),
        unsafe_allow_html=True,
    )

st.markdown("<div style='height:0.65rem;'></div>", unsafe_allow_html=True)

# c) 3 个核心工作标签页
tab_overview, tab_drilldown, tab_ai = st.tabs(
    ["📊 审计总览与图表", "🚨 风险下钻与脏数据隔离", "🤖 可溯源 AI 审计简报"]
)

# --- Tab 1: 审计总览与图表 ---
with tab_overview:
    chart_left, chart_right = st.columns([1.2, 1])
    with chart_left:
        st.plotly_chart(
            build_department_bar_chart(departments_filtered),
            use_container_width=True,
            theme=None,
        )
    with chart_right:
        if not alerts_all:
            st.markdown(
                """
                <div class="lg-card" style="height:340px; display:flex; flex-direction:column; justify-content:center; align-items:center; text-align:center; border-color:rgba(16,185,129,0.35);">
                    <div style="font-size:2.4rem; margin-bottom:0.5rem;">✅</div>
                    <div style="font-size:1.1rem; font-weight:700; color:#6EE7B7;">零风险告警</div>
                    <div style="font-size:0.86rem; color:#94A3B8; margin-top:0.35rem;">当前批次未检出重复报销、疑似拆单或 IQR 大额异常尖峰。</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            st.plotly_chart(
                build_alert_rule_bar_chart(alerts_all),
                use_container_width=True,
                theme=None,
            )

    st.markdown("##### 各部门费用聚合明细")
    if departments_filtered:
        grand_total = float(total_amount_dec) if total_amount_dec > 0 else 0.0
        table_rows = []
        for d in departments_filtered:
            amt_str = str(d.get("total_amount", "0.00"))
            share = (float(Decimal(amt_str)) / grand_total * 100.0) if grand_total > 0 else 0.0
            table_rows.append(
                {
                    "部门": d.get("department", ""),
                    "报销笔数": int(d.get("expense_count", 0)),
                    "总金额（元）": f"¥{amt_str}",
                    "金额占比": round(share, 1),
                }
            )
        df_dept = pd.DataFrame(table_rows)
        st.dataframe(
            df_dept,
            use_container_width=True,
            hide_index=True,
            column_config={
                "部门": st.column_config.TextColumn("部门", width="medium"),
                "报销笔数": st.column_config.NumberColumn("报销笔数", format="%d 笔"),
                "总金额（元）": st.column_config.TextColumn("总金额（精确到分）"),
                "金额占比": st.column_config.ProgressColumn(
                    "金额占比",
                    format="%.1f%%",
                    min_value=0,
                    max_value=100,
                ),
            },
        )
    else:
        st.info("当前筛选条件下暂无部门数据，请在左侧至少勾选一个部门。")

# --- Tab 2: 风险下钻与脏数据隔离 ---
with tab_drilldown:
    f_col1, f_col2 = st.columns([1, 1.4])
    rule_options = ["全部规则"] + sorted(
        {get_rule_meta(str(a.get("rule_name", "")))[0] for a in alerts_all}
    )
    with f_col1:
        selected_rule_label = st.selectbox("按规则类型筛选", options=rule_options)
    with f_col2:
        keyword = st.text_input("按凭证号 / 摘要关键词搜索", placeholder="例如：V2026-0016 或 携程").strip()

    filtered_alerts = []
    for alert in alerts_all:
        rule_label, severity = get_rule_meta(str(alert.get("rule_name", "")))
        if selected_rule_label != "全部规则" and rule_label != selected_rule_label:
            continue
        details = alert.get("details") or {}
        vouchers_text, rows_text = _extract_ref_texts(details)
        if keyword:
            haystack = f"{alert.get('summary', '')} {vouchers_text}".lower()
            if keyword.lower() not in haystack:
                continue
        filtered_alerts.append((alert, rule_label, severity, vouchers_text, rows_text))

    st.caption(f"共匹配 {len(filtered_alerts)} 条风险告警（总计 {len(alerts_all)} 条）")
    if not filtered_alerts:
        st.success("当前筛选条件下没有命中任何风险告警。")
    else:
        for alert, rule_label, severity, vouchers_text, rows_text in filtered_alerts:
            st.markdown(
                render_alert_card(
                    rule_label=rule_label,
                    severity=severity,
                    summary=str(alert.get("summary", "")),
                    vouchers_text=vouchers_text,
                    rows_text=rows_text,
                ),
                unsafe_allow_html=True,
            )
            with st.expander("查看完整告警明细 JSON", expanded=False):
                st.json(alert.get("details", {}))

    st.divider()
    d_head, d_btn = st.columns([3, 1])
    with d_head:
        st.markdown("##### 🧹 隔离的脏数据明细")
    if source_mode == "history":
        st.info("当前为历史批次追溯模式，后端仅持久化了合法流水与告警记录，不包含本次上传瞬间的脏数据明细。")
    elif not dirty_records:
        st.success("本批次所有记录均通过数据体检，无脏数据被隔离。")
    else:
        with d_btn:
            st.download_button(
                label="📥 导出脏数据 CSV",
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

# --- Tab 3: 可溯源 AI 审计简报 ---
with tab_ai:
    a_col1, a_col2 = st.columns([2, 1])
    with a_col1:
        if st.button("✨ 一键生成可溯源 AI 风险简报", type="primary", use_container_width=True):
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
    with a_col2:
        if ai_report is not None:
            st.download_button(
                label="📥 下载简报 (.md)",
                data=str(ai_report.get("report_markdown", "")).encode("utf-8"),
                file_name=f"ledgerguard_report_batch_{batch_id}.md",
                mime="text/markdown",
                use_container_width=True,
            )

    if ai_report is None:
        st.markdown(
            """
            <div class="lg-card" style="text-align:center; padding:2rem;">
                <div style="font-size:1.8rem; margin-bottom:0.4rem;">🤖</div>
                <div style="font-size:1rem; font-weight:700; color:#F8FAFC;">点击上方按钮生成可溯源 AI 审计简报</div>
                <div style="font-size:0.84rem; color:#94A3B8; margin-top:0.35rem;">
                    大模型仅负责将确定性审计 JSON 翻译为管理层中文简报，右侧同步展示后端提取的不可篡改证据清单。
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        rep_left, rep_right = st.columns([1.45, 1])
        with rep_left:
            model_name = _html.escape(str(ai_report.get("model", "unknown")))
            gen_time = _html.escape(str(ai_report.get("generated_at", "")))
            st.markdown(
                f"""
                <div class="lg-report-box">
                    <div class="lg-report-meta">🤖 模型：{model_name} &nbsp;|&nbsp; 生成时间：{gen_time} &nbsp;|&nbsp; 批次 #{batch_id}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            st.markdown(str(ai_report.get("report_markdown", "")))

        with rep_right:
            st.markdown("##### 🔍 确定性溯源证据清单")
            evidence_refs = ai_report.get("evidence_refs", [])
            if not evidence_refs:
                st.success("本批次无异常告警，证据清单为空。")
            else:
                for ref in evidence_refs:
                    rule_label, _ = get_rule_meta(str(ref.get("rule_name", "")))
                    vouchers = "、".join(str(v) for v in ref.get("voucher_ids", [])) or "—"
                    rows = "、".join(f"第{r}行" for r in ref.get("row_numbers", [])) or "—"
                    st.markdown(
                        render_evidence_card(
                            rule_label=rule_label,
                            summary=str(ref.get("summary", "")),
                            vouchers_text=vouchers,
                            rows_text=rows,
                        ),
                        unsafe_allow_html=True,
                    )
