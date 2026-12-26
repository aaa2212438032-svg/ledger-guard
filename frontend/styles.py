"""LedgerGuard 极简大留白企业白底视觉系统与防 XSS 组件渲染器。

设计核心：
- 呼吸感优先：大留白、每行最多 2 栏图表、标题与副标题极简克制。
- 严格统一语义配色：
  - 正常 / 合规 / 主交互：钴蓝 `#1A56FF`、深石板灰 `#0F172A`
  - 高危风险：警示玫红 `#E11D48`（浅红底 `#FFF1F2`）
  - 中危风险：琥珀黄 `#D97706`（浅黄底 `#FFFBEB`）
  - 合规正常 / 在线：翡翠绿 `#059669`（浅绿底 `#ECFDF5`）
  - 已降噪过滤：中性浅灰 `#64748B`（浅灰底 `#F1F5F9`）
"""

from __future__ import annotations

import html

RULE_META_MAP: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复报销", "high"),
    "amount_outliers": ("大额异常尖峰", "high"),
    "keyword_red_flags": ("摘要敏感词", "high"),
    "split_approvals": ("同日拆单", "medium"),
    "split_approvals_window": ("跨日拆单", "medium"),
    "timing_anomalies": ("周末/期末突击", "medium"),
}

SEVERITY_COLOR_MAP: dict[str, str] = {
    "high": "#E11D48",
    "medium": "#D97706",
    "clean": "#059669",
    "denoised": "#64748B",
}

SEVERITY_LABEL_MAP: dict[str, str] = {
    "high": "高危",
    "medium": "中危",
    "clean": "正常",
    "denoised": "已降噪",
}


def get_rule_meta(rule_name: str) -> tuple[str, str]:
    """返回 (中文规则名, 风险等级)；未知规则默认中危。"""
    return RULE_META_MAP.get(rule_name, (rule_name or "未知规则", "medium"))


def get_severity_color(severity: str) -> str:
    return SEVERITY_COLOR_MAP.get(severity, "#D97706")


def get_severity_label(severity: str) -> str:
    return SEVERITY_LABEL_MAP.get(severity, "中危")


def get_custom_css() -> str:
    """返回极简大留白 SaaS 全局 CSS，彻底修复 Streamlit 宽屏留白挤压问题。"""
    return """
    <style>
    html, body, [class*="css"] {
        font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI",
                     "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    }

    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    [data-testid="stDeployButton"],
    .stAppDeployButton,
    [data-testid="stAppDeployButton"] {display: none !important;}
    [data-testid="stToolbar"] {visibility: hidden !important;}
    [data-testid="stAppViewContainer"] {background-color: #FFFFFF;}
    header[data-testid="stHeader"] {
        background-color: transparent !important;
        height: 1.5rem !important;
    }

    /* 彻底放开宽屏容器宽度，避免窄栏挤压 */
    [data-testid="stMainBlockContainer"],
    [data-testid="stAppViewBlockContainer"],
    .block-container {
        max-width: 100% !important;
        width: 100% !important;
        padding-top: 2.1rem !important;
        padding-left: 2.4rem !important;
        padding-right: 2.4rem !important;
        padding-bottom: 2.5rem !important;
    }

    /* 精致紧凑侧边栏 */
    section[data-testid="stSidebar"] {
        background-color: #FAFBFD;
        border-right: 1px solid #F1F5F9;
        width: 260px !important;
        min-width: 250px !important;
        max-width: 270px !important;
    }
    section[data-testid="stSidebar"] .block-container {
        padding-top: 1.2rem !important;
        padding-left: 1.05rem !important;
        padding-right: 1.05rem !important;
        padding-bottom: 3rem !important;
    }

    /* 品牌区 */
    .lg-brand {
        display: flex;
        align-items: center;
        gap: 0.65rem;
        margin-bottom: 0.85rem;
    }
    .lg-brand-mark {
        width: 30px;
        height: 30px;
        border-radius: 8px;
        background: #0F172A;
        color: #FFFFFF;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-size: 0.72rem;
        font-weight: 800;
        flex-shrink: 0;
    }
    .lg-brand-name { font-size: 1.02rem; font-weight: 750; color: #0F172A; line-height: 1.15; }
    .lg-brand-sub { font-size: 0.74rem; color: #64748B; margin-top: 0.1rem; }

    /* 页头 */
    .lg-page-title {
        font-size: 1.65rem;
        font-weight: 780;
        color: #0F172A;
        letter-spacing: -0.025em;
        line-height: 1.2;
    }
    .lg-page-meta {
        font-size: 0.82rem;
        color: #64748B;
        margin-top: 0.25rem;
    }

    /* 板块标题（清爽单行） */
    .lg-widget-head {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 0.5rem;
        margin-bottom: 0.65rem;
    }
    .lg-widget-title {
        font-size: 1rem;
        font-weight: 700;
        color: #0F172A;
        white-space: nowrap;
    }
    .lg-widget-sub {
        font-size: 0.78rem;
        color: #64748B;
        white-space: nowrap;
    }

    /* 无框极简指标项（去掉 AI 感圆角卡片与小彩点，纯排版 + 细竖线分隔） */
    .lg-kpi-card {
        background: transparent;
        border: none;
        border-right: 1px solid #ECEEF2;
        border-radius: 0;
        padding: 0.25rem 1.25rem 0.25rem 0.15rem;
        min-height: 74px;
        display: flex;
        flex-direction: column;
        justify-content: center;
    }
    .lg-kpi-head {
        display: flex;
        align-items: center;
        margin-bottom: 0.3rem;
    }
    .lg-kpi-title {
        font-size: 0.92rem;
        font-weight: 600;
        color: #334155;
        white-space: nowrap;
    }
    .lg-kpi-value {
        font-size: 1.85rem;
        font-weight: 800;
        color: #0F172A;
        letter-spacing: -0.03em;
        font-variant-numeric: tabular-nums;
        line-height: 1.15;
        white-space: nowrap;
        margin-bottom: 0.15rem;
    }
    .lg-kpi-sub {
        font-size: 0.76rem;
        color: #94A3B8;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }

    /* 区块留白卡片容器 */
    .lg-panel-spacer { height: 1.4rem; }

    /* 统一语义徽章 */
    .lg-badge {
        display: inline-flex;
        align-items: center;
        gap: 0.3rem;
        padding: 0.18rem 0.56rem;
        border-radius: 6px;
        font-size: 0.72rem;
        font-weight: 600;
        white-space: nowrap;
    }
    .lg-badge-high { color: #E11D48; background-color: #FFF1F2; border: 1px solid #FECDD3; }
    .lg-badge-medium { color: #D97706; background-color: #FFFBEB; border: 1px solid #FDE68A; }
    .lg-badge-clean { color: #059669; background-color: #ECFDF5; border: 1px solid #A7F3D0; }
    .lg-badge-denoised { color: #64748B; background-color: #F1F5F9; border: 1px solid #E2E8F0; }

    /* 极简细线告警清单行（方案 A：去圆角框、去粗左彩条、去胶囊堆砌） */
    .lg-alert-card {
        background-color: transparent;
        border: none;
        border-top: 1px solid #F1F5F9;
        border-radius: 0;
        padding: 1rem 0.45rem 0.65rem 0.45rem;
        margin-bottom: 0;
        transition: background-color 0.12s ease;
    }
    .lg-alert-card:hover {
        background-color: #FAFBFD;
    }
    .lg-alert-head {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 0.75rem;
        flex-wrap: wrap;
        margin-bottom: 0.3rem;
    }
    .lg-alert-head-left {
        display: flex;
        align-items: baseline;
        gap: 0.45rem;
        flex-wrap: wrap;
    }
    .lg-alert-rule {
        font-size: 0.96rem;
        font-weight: 700;
        color: #0F172A;
    }
    .lg-alert-sev {
        font-size: 0.8rem;
        font-weight: 600;
    }
    .lg-alert-amount {
        font-size: 1.02rem;
        font-weight: 750;
        color: #0F172A;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
    .lg-alert-summary {
        font-size: 0.88rem;
        color: #334155;
        line-height: 1.55;
        margin-bottom: 0.3rem;
    }
    .lg-alert-meta {
        display: flex;
        align-items: baseline;
        justify-content: space-between;
        gap: 0.75rem;
        flex-wrap: wrap;
        font-size: 0.79rem;
        color: #64748B;
    }
    .lg-alert-trace {
        color: #64748B;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 0.78rem;
    }
    .lg-alert-review {
        color: #64748B;
        font-size: 0.79rem;
    }
    .lg-alert-comment {
        font-size: 0.8rem;
        color: #64748B;
        margin-top: 0.22rem;
        line-height: 1.45;
    }

    /* 高危待查优先队列 Top 3（极简无框清单行：去圆角框、去粗左红条、去粉胶囊） */
    .lg-priority-card {
        background-color: transparent;
        border: none;
        border-bottom: 1px solid #F1F5F9;
        border-radius: 0;
        padding: 0.85rem 0.5rem;
        margin-bottom: 0;
        transition: background-color 0.12s ease;
    }
    .lg-priority-card:hover {
        background-color: #F8FAFC;
    }
    .lg-priority-top {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        gap: 0.75rem;
        margin-bottom: 0.28rem;
    }
    .lg-priority-title {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        white-space: nowrap;
    }
    .lg-priority-sev {
        font-size: 0.78rem;
        font-weight: 600;
        display: inline-flex;
        align-items: center;
        gap: 0.3rem;
    }
    .lg-priority-amt {
        font-size: 0.98rem;
        font-weight: 750;
        color: #0F172A;
        font-variant-numeric: tabular-nums;
        white-space: nowrap;
    }
    .lg-priority-meta {
        font-size: 0.8rem;
        color: #475569;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        margin-bottom: 0.18rem;
    }
    .lg-priority-desc {
        font-size: 0.8rem;
        color: #64748B;
        line-height: 1.45;
    }

    /* AI 报告与证据核验卡 */
    .lg-report-box {
        background-color: #F8FAFC;
        border: 1px solid #E5E7EB;
        border-radius: 10px;
        padding: 0.8rem 1.1rem;
        margin-bottom: 0.85rem;
    }
    .lg-report-meta { font-size: 0.8rem; color: #475569; font-weight: 500; }
    .lg-evidence-card {
        background-color: #FFFFFF;
        border: 1px solid #E5E7EB;
        border-left: 3px solid #1A56FF;
        border-radius: 10px;
        padding: 0.8rem 1rem;
        margin-bottom: 0.6rem;
    }
    .lg-evidence-title { font-size: 0.82rem; font-weight: 700; color: #0F172A; margin-bottom: 0.22rem; }
    .lg-evidence-summary { font-size: 0.8rem; color: #475569; line-height: 1.48; margin-bottom: 0.26rem; }
    .lg-evidence-ref {
        font-size: 0.74rem;
        color: #1A56FF;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }

    /* 空状态 */
    .lg-empty-hero { padding: 3rem 1.5rem; max-width: 840px; }
    .lg-empty-kicker { font-size: 0.76rem; font-weight: 700; color: #1A56FF; letter-spacing: 0.06em; margin-bottom: 0.5rem; }
    .lg-empty-title { font-size: 1.95rem; font-weight: 800; color: #0F172A; letter-spacing: -0.03em; margin-bottom: 0.55rem; }
    .lg-empty-desc { font-size: 0.94rem; color: #64748B; line-height: 1.65; max-width: 620px; }
    .lg-steps-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1.1rem; margin-top: 2rem; }
    .lg-step-item { background-color: #F8FAFC; border: 1px solid #E5E7EB; border-radius: 12px; padding: 1.2rem; }
    .lg-step-num { font-size: 0.74rem; font-weight: 700; color: #1A56FF; margin-bottom: 0.35rem; }
    .lg-step-title { font-size: 0.94rem; font-weight: 700; color: #0F172A; margin-bottom: 0.25rem; }
    .lg-step-desc { font-size: 0.8rem; color: #64748B; line-height: 1.5; }

    /* 按钮 */
    .stButton > button[kind="primary"] {
        background-color: #0F172A !important;
        color: #FFFFFF !important;
        border: none !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.85rem !important;
        padding: 0.5rem 1rem !important;
    }
    .stButton > button[kind="primary"]:hover { background-color: #1E293B !important; }
    .stButton > button[kind="secondary"] {
        background-color: #FFFFFF !important;
        color: #0F172A !important;
        border: 1px solid #E2E8F0 !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.85rem !important;
    }
    .stDownloadButton > button {
        background-color: #FFFFFF !important;
        color: #0F172A !important;
        border: 1px solid #CBD5E1 !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.82rem !important;
    }

    /* 顶栏 Tab */
    button[data-baseweb="tab"] {
        font-size: 0.9rem !important;
        font-weight: 500 !important;
        color: #64748B !important;
        padding: 0.6rem 1.05rem !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] {
        color: #0F172A !important;
        font-weight: 700 !important;
    }
    </style>
    """


def render_kpi_card(
    title: str,
    value: str,
    subtitle: str = "",
    accent_color: str = "#1A56FF",
    value_color: str = "#0F172A",
    show_divider: bool = True,
) -> str:
    """渲染无框极简横向指标项 HTML（去卡片边框、彩点与冗余小字，全量 html.escape 防 XSS）。"""
    _ = accent_color  # 保留参数签名向后兼容
    safe_title = html.escape(str(title))
    safe_value = html.escape(str(value))
    safe_val_color = html.escape(str(value_color))
    border_style = "" if show_divider else "border-right: none;"
    sub_html = (
        f'<div class="lg-kpi-sub">{html.escape(str(subtitle))}</div>'
        if str(subtitle).strip()
        else ""
    )
    return (
        f'<div class="lg-kpi-card" style="{border_style}">'
        f'<div class="lg-kpi-head"><span class="lg-kpi-title">{safe_title}</span></div>'
        f'<div class="lg-kpi-value" style="color:{safe_val_color};">{safe_value}</div>'
        f"{sub_html}"
        f"</div>"
    )


def _format_human_timestamp(raw_ts: str) -> str:
    """将 ISO 时间戳（如 2026-12-26T09:53:55+00:00）整理为易读格式（2026-12-26 09:53）。"""
    text = str(raw_ts or "").strip()
    if not text:
        return ""
    if "T" in text:
        date_part, rest = text.split("T", 1)
        time_part = rest.split("+", 1)[0].split("Z", 1)[0][:5]
        return f"{date_part} {time_part}" if time_part else date_part
    return text


def render_alert_card(
    rule_label: str,
    severity: str,
    summary: str,
    vouchers_text: str,
    rows_text: str,
    amount_text: str = "",
    review_status: str = "PENDING",
    reviewer: str = "",
    review_comment: str = "",
    reviewed_at: str = "",
) -> str:
    """渲染极简细线告警清单行（方案 A：去边框与胶囊堆砌，全量 html.escape 防 XSS）。"""
    sev_key = severity if severity in ("high", "medium", "clean", "denoised") else "medium"
    sev_color = get_severity_color(sev_key)
    sev_text = get_severity_label(sev_key)

    safe_rule = html.escape(str(rule_label))
    safe_summary = html.escape(str(summary))
    safe_vouchers = html.escape(str(vouchers_text))
    safe_rows = html.escape(str(rows_text))
    amt_html = (
        f'<span class="lg-alert-amount">{html.escape(str(amount_text))}</span>'
        if amount_text
        else ""
    )

    review_style_map = {
        "PENDING": ("待核查", "#94A3B8"),
        "CONFIRMED": ("确认异常", "#E11D48"),
        "FALSE_POSITIVE": ("已核实误报", "#64748B"),
    }
    rev_label, rev_color = review_style_map.get(
        str(review_status or "PENDING"), ("待核查", "#94A3B8")
    )

    review_parts: list[str] = [
        f'<span style="color:{rev_color};font-weight:600;">{rev_label}</span>'
    ]
    if str(reviewer or "").strip():
        review_parts.append(html.escape(str(reviewer).strip()))
    human_ts = _format_human_timestamp(reviewed_at)
    if human_ts:
        review_parts.append(html.escape(human_ts))
    review_right_html = f'<span class="lg-alert-review">{" · ".join(review_parts)}</span>'

    comment_html = (
        f'<div class="lg-alert-comment">说明：{html.escape(str(review_comment).strip())}</div>'
        if str(review_comment or "").strip()
        else ""
    )

    return (
        f'<div class="lg-alert-card">'
        f'<div class="lg-alert-head">'
        f'<div class="lg-alert-head-left">'
        f'<span class="lg-alert-rule">{safe_rule}</span>'
        f'<span class="lg-alert-sev" style="color:{sev_color};">· {sev_text}</span>'
        f"</div>"
        f"{amt_html}"
        f"</div>"
        f'<div class="lg-alert-summary">{safe_summary}</div>'
        f'<div class="lg-alert-meta">'
        f'<span class="lg-alert-trace">凭证 {safe_vouchers} · {safe_rows}</span>'
        f"{review_right_html}"
        f"</div>"
        f"{comment_html}"
        f"</div>"
    )


def render_priority_risk_card(
    rule_label: str,
    severity: str,
    department: str,
    vouchers_text: str,
    rows_text: str,
    amount_text: str,
    summary: str,
) -> str:
    """渲染极简无框「高危待查优先队列 Top 3」清单行（全量 html.escape 防 XSS）。"""
    sev_key = severity if severity in ("high", "medium") else "medium"
    sev_color = get_severity_color(sev_key)
    sev_text = get_severity_label(sev_key)

    safe_rule = html.escape(str(rule_label))
    safe_dept = html.escape(str(department))
    safe_vouchers = html.escape(str(vouchers_text))
    safe_rows = html.escape(str(rows_text))
    safe_amt = html.escape(str(amount_text))
    safe_summary = html.escape(str(summary))

    return (
        f'<div class="lg-priority-card">'
        f'<div class="lg-priority-top">'
        f'<div class="lg-priority-title">'
        f'<b style="font-size:0.9rem;color:#0F172A;">{safe_rule}</b>'
        f'<span class="lg-priority-sev" style="color:{sev_color};">· {sev_text}</span>'
        f"</div>"
        f'<span class="lg-priority-amt">{safe_amt}</span>'
        f"</div>"
        f'<div class="lg-priority-meta">{safe_dept} · {safe_vouchers} · {safe_rows}</div>'
        f'<div class="lg-priority-desc">{safe_summary}</div>'
        f"</div>"
    )


def render_evidence_card(
    rule_label: str,
    summary: str,
    vouchers_text: str,
    rows_text: str,
) -> str:
    """渲染 AI 简报右栏的确定性溯源证据卡片 HTML（全量 html.escape 防 XSS）。"""
    safe_rule = html.escape(str(rule_label))
    safe_summary = html.escape(str(summary))
    safe_vouchers = html.escape(str(vouchers_text))
    safe_rows = html.escape(str(rows_text))
    return (
        f'<div class="lg-evidence-card">'
        f'<div class="lg-evidence-title">{safe_rule}</div>'
        f'<div class="lg-evidence-summary">{safe_summary}</div>'
        f'<div class="lg-evidence-ref">凭证：{safe_vouchers} · 行号：{safe_rows}</div>'
        f"</div>"
    )


def render_empty_state() -> str:
    """渲染极简白底引导页。"""
    return """
    <div class="lg-empty-hero">
        <div class="lg-empty-kicker">LEDGERGUARD AUDIT WORKBENCH</div>
        <div class="lg-empty-title">企业费用流水异常排查与审计工作台</div>
        <div class="lg-empty-desc">
            基于确定性规则引擎、整数分持久化与按凭证去重风险敞口核算，精准识别重复报销、跨日拆单、大额异常尖峰、周末/期末突击与摘要红旗词。
        </div>
        <div class="lg-steps-grid">
            <div class="lg-step-item">
                <div class="lg-step-num">01 / 数据接入</div>
                <div class="lg-step-title">上传或加载演示账单</div>
                <div class="lg-step-desc">在左侧上传企业费用流水 CSV，或点击「一键体验演示账单」。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">02 / 规则与降噪</div>
                <div class="lg-step-title">调节窗口与重要性门槛</div>
                <div class="lg-step-desc">按内控口径调整拆单窗口与重要性金额门槛，一键过滤低额噪音。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">03 / 溯源核验</div>
                <div class="lg-step-title">逐笔核对与 AI 简报</div>
                <div class="lg-step-desc">在风险明细与原始流水间双向核对凭证号与行号，生成可溯源简报。</div>
            </div>
        </div>
    </div>
    """
