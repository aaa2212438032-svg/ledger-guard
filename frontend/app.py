"""LedgerGuard 财务审计工作台（极简白底 + 钴蓝 + 柔薰衣草紫 SaaS 风格）。"""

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
    build_department_bar_chart,
    build_risk_heatmap_chart,
    build_spend_trend_line_chart,
)
from frontend.demo_data import get_demo_csv_bytes
from frontend.styles import (
    get_custom_css,
    get_rule_meta,
    render_alert_card,
    render_empty_state,
    render_evidence_card,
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
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _apply_upload_result(
    upload_res: dict[str, Any],
    summary_res: dict[str, Any],
    expenses_res: dict[str, Any] | None = None,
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
    st.session_state["expenses"] = (expenses_res or {}).get("expenses", [])
    st.session_state["ai_report"] = None


def _apply_history_result(
    batch_id: int,
    summary_res: dict[str, Any],
    alerts_res: dict[str, Any],
    expenses_res: dict[str, Any] | None = None,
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
    st.session_state["expenses"] = (expenses_res or {}).get("expenses", [])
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


_init_session_state()

# ==============================================================================
# 左侧纯白导航栏（仿 OnTheGo 简洁结构）
# ==============================================================================
with st.sidebar:
    st.markdown(
        """
        <div class="lg-brand">
            <span class="lg-brand-mark">LG</span>
            <div>
                <div class="lg-brand-name">LedgerGuard</div>
                <div class="lg-brand-sub">audit solution</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    alert_total = len(st.session_state["alerts"])
    dirty_total = len(st.session_state["dirty_records"])
    alert_badge = f'<span class="lg-nav-count">{alert_total}</span>' if alert_total > 0 else ""
    dirty_badge = f'<span class="lg-nav-count">{dirty_total}</span>' if dirty_total > 0 else ""
    st.markdown(
        f"""
        <div class="lg-nav-item lg-nav-item-active"><span>审计分析</span></div>
        <div class="lg-nav-item"><span>风险告警</span>{alert_badge}</div>
        <div class="lg-nav-item"><span>脏数据隔离</span>{dirty_badge}</div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:0.6rem;'></div>", unsafe_allow_html=True)
    api_url_input = st.text_input(
        "后端服务地址",
        value=st.session_state["api_url"],
        label_visibility="collapsed",
        help="FastAPI 服务地址",
    ).strip()
    st.session_state["api_url"] = api_url_input or DEFAULT_API_URL
    client = LedgerGuardAPIClient(base_url=st.session_state["api_url"])

    try:
        health = client.check_health()
        version = html.escape(str(health.get("version", "unknown")))
        st.markdown(
            f'<div style="margin-bottom:0.65rem;"><span class="lg-badge lg-badge-clean">● 在线 · v{version}</span></div>',
            unsafe_allow_html=True,
        )
        backend_online = True
    except APIClientError:
        st.markdown(
            '<div style="margin-bottom:0.4rem;"><span class="lg-badge lg-badge-high">● 服务离线</span></div>',
            unsafe_allow_html=True,
        )
        st.caption("请启动：`uvicorn src.api:app --reload`")
        backend_online = False

    st.divider()
    st.caption("数据接入")
    uploaded_file = st.file_uploader(
        "上传报销流水 CSV",
        type=["csv"],
        label_visibility="collapsed",
    )

    if st.button("开始审计排查", type="primary", use_container_width=True, disabled=not backend_online):
        if uploaded_file is None:
            st.warning("请先选择 `.csv` 文件，或点击「加载演示账单」。")
        else:
            try:
                with st.spinner("正在执行清洗与审计..."):
                    upload_res = client.upload_audit_csv(uploaded_file.name, uploaded_file.getvalue())
                    summary_res = client.get_batch_summary(upload_res["batch_id"])
                    expenses_res = client.get_batch_expenses(upload_res["batch_id"])
                    _apply_upload_result(upload_res, summary_res, expenses_res)
            except APIClientError as exc:
                st.error(exc.message)

    if st.button("加载演示账单", type="secondary", use_container_width=True, disabled=not backend_online):
        try:
            demo_name, demo_bytes = get_demo_csv_bytes()
            with st.spinner("正在加载演示账单..."):
                upload_res = client.upload_audit_csv(demo_name, demo_bytes)
                summary_res = client.get_batch_summary(upload_res["batch_id"])
                expenses_res = client.get_batch_expenses(upload_res["batch_id"])
                _apply_upload_result(upload_res, summary_res, expenses_res)
        except APIClientError as exc:
            st.error(exc.message)

    st.markdown("<div style='height:0.35rem;'></div>", unsafe_allow_html=True)
    history_batch_id = st.number_input("历史批次号", min_value=1, step=1, value=1)
    if st.button("加载历史批次", type="secondary", use_container_width=True, disabled=not backend_online):
        try:
            with st.spinner(f"查询批次 #{int(history_batch_id)}..."):
                summary_res = client.get_batch_summary(int(history_batch_id))
                alerts_res = client.get_batch_alerts(int(history_batch_id))
                expenses_res = client.get_batch_expenses(int(history_batch_id))
                _apply_history_result(int(history_batch_id), summary_res, alerts_res, expenses_res)
        except APIClientError as exc:
            st.error(exc.message)

    # 部门筛选
    all_depts = [str(d.get("department", "")) for d in st.session_state["departments"] if d.get("department")]
    selected_depts: list[str] = all_depts
    if all_depts:
        st.divider()
        st.caption("部门筛选")
        selected_depts = st.multiselect(
            "选择部门",
            options=all_depts,
            default=all_depts,
            label_visibility="collapsed",
        )

    # 底部洁净率进度条（仿 OnTheGo 左下角 Current sales 进度条）
    meta_sb = st.session_state["upload_meta"]
    sb_total = meta_sb.get("total_rows")
    sb_clean = int(meta_sb.get("clean_rows") or 0)
    if sb_total and sb_total > 0:
        pct = min(100.0, (sb_clean / sb_total) * 100.0)
        st.markdown(
            f"""
            <div class="lg-sidebar-progress">
                <div class="lg-sidebar-progress-label">数据洁净率</div>
                <div class="lg-sidebar-progress-val">{sb_clean} / {sb_total} <span>({pct:.1f}%)</span></div>
                <div class="lg-progress-track">
                    <div class="lg-progress-fill" style="width: {pct:.1f}%;"></div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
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
departments_all: list[dict[str, Any]] = st.session_state["departments"]
alerts_all: list[dict[str, Any]] = st.session_state["alerts"]
dirty_records: list[dict[str, Any]] = st.session_state["dirty_records"]

departments_filtered = [
    d for d in departments_all if str(d.get("department", "")) in selected_depts
]

total_rows = meta.get("total_rows")
clean_rows = int(meta.get("clean_rows") or 0)
dirty_rows = meta.get("dirty_rows")
clean_rate: float | None = (clean_rows / total_rows * 100.0) if (total_rows and total_rows > 0) else None
total_amount_dec = sum(
    (Decimal(str(d.get("total_amount", "0.00"))) for d in departments_filtered),
    start=Decimal("0.00"),
)
avg_per_dept = (
    total_amount_dec / Decimal(len(departments_filtered))
    if departments_filtered
    else Decimal("0.00")
)

# 顶部标题行（仿 Analytics + 右上角导出按钮）
head_left, head_right = st.columns([4, 1.15])
with head_left:
    safe_file = html.escape(str(meta.get("source_file", "—")))
    mode_text = "实时上传" if source_mode == "upload" else "历史追溯"
    st.markdown(
        f"""
        <div style="display:flex; align-items:baseline; gap:0.85rem; margin-bottom:0.2rem;">
            <span class="lg-page-title">审计分析</span>
            <span class="lg-page-meta">批次 #{batch_id} &nbsp;·&nbsp; {safe_file} &nbsp;·&nbsp; {mode_text}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
with head_right:
    if dirty_records:
        st.download_button(
            label="导出脏数据 CSV ↑",
            data=_dirty_records_to_csv_bytes(dirty_records),
            file_name=f"dirty_records_batch_{batch_id}.csv",
            mime="text/csv",
            use_container_width=True,
        )

tab_overview, tab_raw, tab_drilldown, tab_ai = st.tabs(
    ["分析总览", "原始流水数据", "风险明细与脏数据", "AI 风险简报"]
)

# --- Tab 1: 仿 OnTheGo 三栏分析视图 + 下方两栏明细与 AI 快捷卡 ---
with tab_overview:
    st.markdown("<div style='height:0.5rem;'></div>", unsafe_allow_html=True)
    col_left, col_mid, col_right = st.columns([1.08, 1.32, 1.05])

    with col_left:
        badge_html = (
            f'<span class="lg-badge lg-badge-clean">{clean_rate:.1f}% 洁净</span>'
            if clean_rate is not None
            else f'<span class="lg-badge lg-badge-medium">{len(alerts_all)} 项告警</span>'
        )
        st.markdown(
            f"""
            <div class="lg-widget-head">
                <span class="lg-widget-title">合法报销总额</span>
                <span class="lg-widget-link">{len(departments_filtered)} 个部门</span>
            </div>
            <div class="lg-big-metric">
                <span class="lg-big-metric-val">¥{total_amount_dec:,.2f}</span>
                {badge_html}
            </div>
            <div class="lg-big-metric-sub">部门均值 ¥{avg_per_dept:,.2f} · 合法 {clean_rows} 笔</div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_spend_trend_line_chart(departments_filtered),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    with col_mid:
        st.markdown(
            """
            <div class="lg-widget-head">
                <span class="lg-widget-title">部门支出</span>
                <span style="font-size:0.74rem; color:#94A3B8;">
                    <span style="color:#1A56FF;">■</span> 核心 &nbsp;
                    <span style="color:#B4A5F8;">■</span> 浮动 &nbsp;
                    --- 均值
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_department_bar_chart(departments_filtered),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    with col_right:
        st.markdown(
            f"""
            <div class="lg-widget-head">
                <span class="lg-widget-title">风险矩阵</span>
                <span style="font-size:0.74rem; color:#94A3B8;">共 {len(alerts_all)} 项</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.plotly_chart(
            build_risk_heatmap_chart(departments_filtered, alerts_all),
            use_container_width=True,
            theme=None,
            config={"displayModeBar": False},
        )

    st.markdown("<div style='height:0.65rem;'></div>", unsafe_allow_html=True)

    # 下半区：左 部门/流水极简明细表 + 右 柔和 AI 简报入口卡
    bottom_left, bottom_right = st.columns([1.85, 1])
    with bottom_left:
        st.markdown(
            f"""
            <div class="lg-widget-head">
                <span><span class="lg-widget-title">各部门汇总</span> <span style="font-size:0.78rem; color:#94A3B8; margin-left:0.5rem;">{len(departments_filtered)} departments</span></span>
                <span class="lg-widget-link">精确到分</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if departments_filtered:
            grand_total = float(total_amount_dec) if total_amount_dec > 0 else 0.0
            rows_data = []
            for d in departments_filtered:
                amt_str = str(d.get("total_amount", "0.00"))
                share = (float(Decimal(amt_str)) / grand_total * 100.0) if grand_total > 0 else 0.0
                rows_data.append(
                    {
                        "部门": d.get("department", ""),
                        "笔数": int(d.get("expense_count", 0)),
                        "总金额（元）": f"¥{amt_str}",
                        "占比": round(share, 1),
                    }
                )
            st.dataframe(
                pd.DataFrame(rows_data),
                use_container_width=True,
                hide_index=True,
                column_config={
                    "部门": st.column_config.TextColumn("部门"),
                    "笔数": st.column_config.NumberColumn("笔数", format="%d 笔"),
                    "总金额（元）": st.column_config.TextColumn("总金额"),
                    "占比": st.column_config.ProgressColumn("占比", format="%.1f%%", min_value=0, max_value=100),
                },
            )
        else:
            st.info("请在左侧至少勾选一个部门。")

    with bottom_right:
        dirty_text = f"{dirty_rows} 条" if dirty_rows is not None else "—"
        st.markdown(
            f"""
            <div class="lg-widget-head">
                <span class="lg-widget-title">审计简报</span>
                <span class="lg-widget-link">可溯源</span>
            </div>
            <div class="lg-soft-promo">
                <div class="lg-soft-promo-title">发现 <span class="lg-soft-promo-accent">{len(alerts_all)} 项</span> 风险告警</div>
                <div class="lg-soft-promo-desc">
                    本批次隔离脏数据 <b>{dirty_text}</b>。<br/>
                    切换至顶部「AI 风险简报」标签页，即可基于确定性证据生成管理层中文报告。
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

# --- Tab 2: 原始流水数据 ---
with tab_raw:
    raw_expenses: list[dict[str, Any]] = st.session_state.get("expenses", [])
    # 构建命中告警的行号 -> 规则中文名映射，方便核查原始流水时一眼看出哪些行异常
    flagged_row_map: dict[int, list[str]] = {}
    for alert in alerts_all:
        rule_label, _ = get_rule_meta(str(alert.get("rule_name", "")))
        details = alert.get("details") or {}
        if isinstance(details.get("row_numbers"), list):
            for rn in details["row_numbers"]:
                flagged_row_map.setdefault(int(rn), []).append(rule_label)
        elif details.get("row_number") is not None:
            flagged_row_map.setdefault(int(details["row_number"]), []).append(rule_label)

    if not raw_expenses and backend_online:
        try:
            raw_expenses = client.get_batch_expenses(batch_id).get("expenses", [])
            st.session_state["expenses"] = raw_expenses
        except APIClientError:
            raw_expenses = []

    if not raw_expenses:
        st.info("当前批次暂无可展示的合法原始流水（可尝试重新点击「加载演示账单」或「加载历史批次」）。")
    else:
        r_col1, r_col2, r_col3, r_col4 = st.columns([1.1, 1, 1.5, 1])
        all_cats = ["全部类别"] + sorted({str(e.get("category", "")) for e in raw_expenses if e.get("category")})
        with r_col1:
            selected_cat = st.selectbox("费用类别", options=all_cats, key="raw_cat_filter")
        with r_col2:
            status_filter = st.selectbox("审计状态", options=["全部", "仅异常", "仅正常"], key="raw_status_filter")
        with r_col3:
            raw_kw = st.text_input("搜索凭证 / 供应商 / 备注", placeholder="例如：V2026-0016、携程、住宿", key="raw_kw").strip()

        filtered_rows = []
        for e in raw_expenses:
            dept = str(e.get("department", ""))
            if selected_depts and dept not in selected_depts:
                continue
            cat = str(e.get("category", ""))
            if selected_cat != "全部类别" and cat != selected_cat:
                continue
            rn = int(e.get("row_number", 0))
            hit_rules = sorted(set(flagged_row_map.get(rn, [])))
            is_flagged = bool(hit_rules)
            if status_filter == "仅异常" and not is_flagged:
                continue
            if status_filter == "仅正常" and is_flagged:
                continue
            if raw_kw:
                haystack = f"{e.get('voucher_id', '')} {e.get('vendor', '')} {e.get('note', '')} {dept}".lower()
                if raw_kw.lower() not in haystack:
                    continue
            filtered_rows.append(
                {
                    "原始行号": rn,
                    "凭证号": e.get("voucher_id", ""),
                    "日期": e.get("expense_date", ""),
                    "部门": dept,
                    "费用类别": cat,
                    "供应商": e.get("vendor", ""),
                    "金额（元）": f"¥{e.get('amount', '0.00')}",
                    "备注": e.get("note", ""),
                    "审计状态": f"异常（{' / '.join(hit_rules)}）" if is_flagged else "正常",
                }
            )

        with r_col4:
            st.markdown("<div style='height:1.75rem;'></div>", unsafe_allow_html=True)
            if filtered_rows:
                buf = io.StringIO()
                writer = csv.DictWriter(buf, fieldnames=list(filtered_rows[0].keys()))
                writer.writeheader()
                writer.writerows(filtered_rows)
                st.download_button(
                    label="导出当前流水 CSV ↑",
                    data=buf.getvalue().encode("utf-8-sig"),
                    file_name=f"expenses_batch_{batch_id}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

        st.caption(f"显示 {len(filtered_rows)} 笔 / 共 {len(raw_expenses)} 笔合法入库流水（与左侧部门筛选实时联动）")
        if filtered_rows:
            st.dataframe(
                pd.DataFrame(filtered_rows),
                use_container_width=True,
                hide_index=True,
                height=460,
            )
        else:
            st.warning("当前筛选条件下没有匹配的原始流水。")

# --- Tab 3: 风险明细与脏数据 ---
with tab_drilldown:
    f_col1, f_col2 = st.columns([1, 1.5])
    rule_options = ["全部规则"] + sorted(
        {get_rule_meta(str(a.get("rule_name", "")))[0] for a in alerts_all}
    )
    with f_col1:
        selected_rule_label = st.selectbox("按规则类型筛选", options=rule_options)
    with f_col2:
        keyword = st.text_input("按凭证号或摘要搜索", placeholder="例如：V2026-0016 或 携程").strip()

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

    st.caption(f"匹配 {len(filtered_alerts)} 项 / 共 {len(alerts_all)} 项")
    if not filtered_alerts:
        st.success("当前筛选条件下没有命中风险告警。")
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
            with st.expander("查看原始告警明细", expanded=False):
                st.json(alert.get("details", {}))

    st.markdown("<div style='height:1rem;'></div>", unsafe_allow_html=True)
    st.markdown('<div class="lg-widget-title" style="margin-bottom:0.45rem;">隔离的脏数据</div>', unsafe_allow_html=True)
    if source_mode == "history":
        st.info("当前为历史批次追溯模式，不含本次上传瞬间的脏数据明细。")
    elif not dirty_records:
        st.success("本批次所有记录均通过校验，无脏数据。")
    else:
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

# --- Tab 3: AI 风险简报 ---
with tab_ai:
    a_col1, a_col2 = st.columns([1.4, 3.6])
    with a_col1:
        if st.button("生成 AI 风险简报", type="primary", use_container_width=True):
            try:
                with st.spinner("正在汇总确定性证据并生成简报..."):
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
                label="下载 Markdown 简报 ↑",
                data=str(ai_report.get("report_markdown", "")).encode("utf-8"),
                file_name=f"ledgerguard_report_batch_{batch_id}.md",
                mime="text/markdown",
            )

    if ai_report is None:
        st.markdown(
            """
            <div class="lg-soft-promo" style="margin-top:0.65rem; padding:1.8rem;">
                <div class="lg-soft-promo-title">尚未生成本批次 <span class="lg-soft-promo-accent">AI 风险简报</span></div>
                <div class="lg-soft-promo-desc">
                    点击上方按钮后，左栏展示管理层中文简报，右栏同步锁定由后端确定性提取的凭证号与原始行号证据清单。
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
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
            st.markdown(str(ai_report.get("report_markdown", "")))

        with rep_right:
            st.markdown('<div class="lg-widget-title" style="margin-bottom:0.5rem;">溯源证据清单</div>', unsafe_allow_html=True)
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
