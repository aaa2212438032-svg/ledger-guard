"""LedgerGuard 视觉系统与防 XSS 组件渲染器（对标现代极简白底 SaaS 风格）。

配色与设计特征：
- 画布：纯净白底 `#FFFFFF`，去重边框，靠留白与柔和色块拉开层次。
- 主色组合：钴蓝 `#1A56FF` + 柔薰衣草紫 `#B4A5F8` / `#F2F0FF` + 墨黑 `#0F172A`（主操作按钮）。
- 状态色：低饱和柔底绿（正常）、珊瑚红 `#E11D48`（高风险/计数徽标）、暖琥珀（中风险）。
- 安全规范：所有动态文本均强制经过 `html.escape()` 转义，防 XSS 注入。
"""

from __future__ import annotations

import html

# 规则英文键 -> (中文名称, 风险等级 high/medium/clean)
RULE_META_MAP: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复报销", "high"),
    "amount_outliers": ("大额异常尖峰", "high"),
    "split_approvals": ("疑似拆单", "medium"),
}

SEVERITY_COLOR_MAP: dict[str, str] = {
    "high": "#1A56FF",
    "medium": "#B4A5F8",
    "clean": "#10B981",
}

SEVERITY_DOT_MAP: dict[str, str] = {
    "high": "#E11D48",
    "medium": "#F59E0B",
    "clean": "#10B981",
}

SEVERITY_LABEL_MAP: dict[str, str] = {
    "high": "高风险",
    "medium": "中风险",
    "clean": "正常",
}


def get_rule_meta(rule_name: str) -> tuple[str, str]:
    """返回 (中文规则名, 风险等级)；未知规则默认中风险。"""
    return RULE_META_MAP.get(rule_name, (rule_name or "未知规则", "medium"))


def get_severity_color(severity: str) -> str:
    return SEVERITY_COLOR_MAP.get(severity, "#B4A5F8")


def get_severity_dot(severity: str) -> str:
    return SEVERITY_DOT_MAP.get(severity, "#F59E0B")


def get_severity_label(severity: str) -> str:
    return SEVERITY_LABEL_MAP.get(severity, "中风险")


def get_custom_css() -> str:
    """返回极简纯白 + 钴蓝 + 薰衣草紫 SaaS 全局 CSS。"""
    return """
    <style>
    html, body, [class*="css"] {
        font-family: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI",
                     "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    }

    /* 隐藏 Streamlit 默认冗余元素 */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    [data-testid="stDeployButton"] {display: none;}
    [data-testid="stAppViewContainer"] {background-color: #FFFFFF;}
    header[data-testid="stHeader"] {
        background-color: transparent !important;
        height: 2.6rem !important;
    }

    .block-container {
        padding-top: 3.6rem !important;
        padding-bottom: 2.5rem !important;
        max-width: 1400px;
    }

    /* 极简纯白左侧导航栏 + 细竖线分割 */
    section[data-testid="stSidebar"] {
        background-color: #FFFFFF;
        border-right: 1px solid #F1F5F9;
    }
    section[data-testid="stSidebar"] .block-container {
        padding-top: 1.25rem;
    }

    /* 品牌区 */
    .lg-brand {
        display: flex;
        align-items: center;
        gap: 0.6rem;
        margin-bottom: 1.25rem;
    }
    .lg-brand-mark {
        width: 28px;
        height: 28px;
        border-radius: 50%;
        background: linear-gradient(135deg, #1A56FF 0%, #6366F1 100%);
        color: #FFFFFF;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-size: 0.72rem;
        font-weight: 800;
        flex-shrink: 0;
    }
    .lg-brand-name {
        font-size: 1rem;
        font-weight: 750;
        color: #0F172A;
        line-height: 1.15;
    }
    .lg-brand-sub {
        font-size: 0.72rem;
        color: #94A3B8;
        margin-top: 0.1rem;
    }

    /* 左侧激活导航项（柔薰衣草高亮块） */
    .lg-nav-item {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 0.52rem 0.75rem;
        border-radius: 8px;
        font-size: 0.84rem;
        font-weight: 500;
        color: #475569;
        margin-bottom: 0.2rem;
    }
    .lg-nav-item-active {
        background-color: #F2F0FF;
        color: #0F172A;
        font-weight: 600;
    }
    .lg-nav-count {
        background-color: #E11D48;
        color: #FFFFFF;
        font-size: 0.68rem;
        font-weight: 700;
        padding: 0.08rem 0.42rem;
        border-radius: 4px;
        line-height: 1.3;
    }

    /* 左侧底部洁净率进度卡 */
    .lg-sidebar-progress {
        margin-top: 1.1rem;
        padding-top: 0.9rem;
        border-top: 1px solid #F1F5F9;
    }
    .lg-sidebar-progress-label {
        font-size: 0.74rem;
        color: #94A3B8;
        margin-bottom: 0.22rem;
    }
    .lg-sidebar-progress-val {
        font-size: 0.95rem;
        font-weight: 700;
        color: #0F172A;
        font-variant-numeric: tabular-nums;
        margin-bottom: 0.45rem;
    }
    .lg-sidebar-progress-val span {
        color: #94A3B8;
        font-weight: 500;
        font-size: 0.82rem;
    }
    .lg-progress-track {
        width: 100%;
        height: 6px;
        background-color: #F1F5F9;
        border-radius: 999px;
        overflow: hidden;
    }
    .lg-progress-fill {
        height: 100%;
        background-color: #0F172A;
        border-radius: 999px;
    }

    /* 顶部极简页头 */
    .lg-topbar {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        margin-bottom: 1.25rem;
        padding-bottom: 0.75rem;
        border-bottom: 1px solid #F1F5F9;
    }
    .lg-page-title {
        font-size: 1.65rem;
        font-weight: 750;
        color: #0F172A;
        letter-spacing: -0.025em;
        line-height: 1.15;
    }
    .lg-page-meta {
        font-size: 0.82rem;
        color: #94A3B8;
    }

    /* 板块标题行（左侧黑粗标题 + 右侧钴蓝微链接感文字） */
    .lg-widget-head {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        margin-bottom: 0.45rem;
    }
    .lg-widget-title {
        font-size: 1rem;
        font-weight: 700;
        color: #0F172A;
        letter-spacing: -0.01em;
    }
    .lg-widget-link {
        font-size: 0.78rem;
        font-weight: 600;
        color: #1A56FF;
    }

    /* 大数字指标（无沉重框线，纯排版张力） */
    .lg-big-metric {
        display: flex;
        align-items: center;
        gap: 0.6rem;
        margin-top: 0.25rem;
        margin-bottom: 0.25rem;
    }
    .lg-big-metric-val {
        font-size: 1.75rem;
        font-weight: 780;
        color: #0F172A;
        letter-spacing: -0.03em;
        font-variant-numeric: tabular-nums;
        line-height: 1.1;
    }
    .lg-big-metric-sub {
        font-size: 0.78rem;
        color: #94A3B8;
        margin-bottom: 0.4rem;
    }

    /* KPI 指标卡（保留函数契约，采用无重边框极简柔底） */
    .lg-kpi-card {
        background-color: #FFFFFF;
        border: 1px solid #F1F5F9;
        border-radius: 12px;
        padding: 0.85rem 1rem;
        transition: background-color 0.15s ease;
    }
    .lg-kpi-card:hover {
        background-color: #F8F9FC;
    }
    .lg-kpi-title {
        font-size: 0.76rem;
        font-weight: 500;
        color: #94A3B8;
        margin-bottom: 0.35rem;
    }
    .lg-kpi-value {
        font-size: 1.45rem;
        font-weight: 750;
        color: #0F172A;
        letter-spacing: -0.025em;
        font-variant-numeric: tabular-nums;
        line-height: 1.15;
        margin-bottom: 0.25rem;
    }
    .lg-kpi-sub {
        font-size: 0.75rem;
        color: #64748B;
    }

    /* 徽章样式：参考 +17.5% 柔绿胶囊 */
    .lg-badge {
        display: inline-flex;
        align-items: center;
        gap: 0.3rem;
        padding: 0.16rem 0.52rem;
        border-radius: 6px;
        font-size: 0.72rem;
        font-weight: 600;
        white-space: nowrap;
    }
    .lg-badge-clean {
        color: #059669;
        background-color: #ECFDF5;
    }
    .lg-badge-high {
        color: #E11D48;
        background-color: #FFF1F2;
    }
    .lg-badge-medium {
        color: #B45309;
        background-color: #FFFBEB;
    }

    /* 极简交易/告警行（仿 Transactions 无外框细分隔线） */
    .lg-alert-card {
        background-color: #FFFFFF;
        border-bottom: 1px solid #F1F5F9;
        padding: 0.8rem 0.35rem;
        display: flex;
        flex-direction: column;
        gap: 0.24rem;
    }
    .lg-alert-head {
        display: flex;
        align-items: center;
        gap: 0.55rem;
        flex-wrap: wrap;
    }
    .lg-status-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        display: inline-block;
    }
    .lg-alert-rule {
        font-size: 0.86rem;
        font-weight: 650;
        color: #0F172A;
    }
    .lg-alert-summary {
        font-size: 0.88rem;
        color: #334155;
        line-height: 1.45;
        font-variant-numeric: tabular-nums;
    }
    .lg-alert-meta {
        font-size: 0.74rem;
        color: #94A3B8;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    /* 右下角柔和灰紫 promo/AI 卡片（仿 Wow! 卡片） */
    .lg-soft-promo {
        background: linear-gradient(155deg, #F5F6FA 0%, #EEF0F9 100%);
        border-radius: 16px;
        padding: 1.25rem 1.35rem;
        margin-top: 0.45rem;
    }
    .lg-soft-promo-title {
        font-size: 0.96rem;
        font-weight: 700;
        color: #0F172A;
        margin-bottom: 0.3rem;
    }
    .lg-soft-promo-accent {
        color: #1A56FF;
        font-weight: 700;
    }
    .lg-soft-promo-desc {
        font-size: 0.8rem;
        color: #64748B;
        line-height: 1.5;
    }

    /* AI 报告容器 */
    .lg-report-box {
        background-color: #F8F9FC;
        border-radius: 12px;
        padding: 0.85rem 1.15rem;
        margin-bottom: 0.65rem;
    }
    .lg-report-meta {
        font-size: 0.78rem;
        color: #475569;
        font-weight: 500;
    }

    /* 溯源证据卡片 */
    .lg-evidence-card {
        background-color: #F8F7FF;
        border-radius: 10px;
        padding: 0.72rem 0.92rem;
        margin-bottom: 0.55rem;
    }
    .lg-evidence-title {
        font-size: 0.8rem;
        font-weight: 700;
        color: #1A56FF;
        margin-bottom: 0.2rem;
    }
    .lg-evidence-summary {
        font-size: 0.8rem;
        color: #334155;
        line-height: 1.45;
        margin-bottom: 0.22rem;
        font-variant-numeric: tabular-nums;
    }
    .lg-evidence-ref {
        font-size: 0.72rem;
        color: #64748B;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    /* 极简空状态 */
    .lg-empty-hero {
        padding: 3rem 1.5rem;
        max-width: 820px;
    }
    .lg-empty-kicker {
        font-size: 0.76rem;
        font-weight: 700;
        color: #1A56FF;
        letter-spacing: 0.05em;
        margin-bottom: 0.5rem;
    }
    .lg-empty-title {
        font-size: 2rem;
        font-weight: 800;
        color: #0F172A;
        letter-spacing: -0.03em;
        margin-bottom: 0.55rem;
        line-height: 1.2;
    }
    .lg-empty-desc {
        font-size: 0.94rem;
        color: #64748B;
        line-height: 1.6;
        max-width: 600px;
    }
    .lg-steps-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 1rem;
        margin-top: 2rem;
    }
    .lg-step-item {
        background-color: #F7F8FC;
        border-radius: 14px;
        padding: 1.15rem 1.2rem;
    }
    .lg-step-num {
        font-size: 0.72rem;
        font-weight: 700;
        color: #1A56FF;
        margin-bottom: 0.35rem;
    }
    .lg-step-title {
        font-size: 0.94rem;
        font-weight: 700;
        color: #0F172A;
        margin-bottom: 0.25rem;
    }
    .lg-step-desc {
        font-size: 0.8rem;
        color: #64748B;
        line-height: 1.48;
    }

    /* 主按钮：墨黑 `#0F172A` 利落圆角（仿 Export as CSV 按钮） */
    .stButton > button[kind="primary"] {
        background-color: #0F172A !important;
        color: #FFFFFF !important;
        border: none !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.84rem !important;
        padding: 0.48rem 0.95rem !important;
    }
    .stButton > button[kind="primary"]:hover {
        background-color: #1E293B !important;
    }
    .stButton > button[kind="secondary"] {
        background-color: #F2F0FF !important;
        color: #0F172A !important;
        border: none !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.84rem !important;
    }
    .stButton > button[kind="secondary"]:hover {
        background-color: #E5E0FF !important;
    }
    .stDownloadButton > button {
        background-color: #0F172A !important;
        color: #FFFFFF !important;
        border: none !important;
        border-radius: 8px !important;
        font-weight: 600 !important;
        font-size: 0.82rem !important;
    }

    /* 标签页去重边框 */
    button[data-baseweb="tab"] {
        font-size: 0.88rem !important;
        font-weight: 500 !important;
        color: #94A3B8 !important;
        padding: 0.5rem 0.9rem !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] {
        color: #0F172A !important;
        font-weight: 700 !important;
    }
    </style>
    """


def render_kpi_card(title: str, value: str, subtitle: str, accent_color: str = "#1A56FF") -> str:
    """渲染单张极简 KPI 指标卡 HTML（全量 html.escape 防 XSS）。"""
    safe_title = html.escape(str(title))
    safe_value = html.escape(str(value))
    safe_subtitle = html.escape(str(subtitle))
    safe_color = html.escape(str(accent_color))
    return (
        f'<div class="lg-kpi-card">'
        f'<div class="lg-kpi-title"><span class="lg-status-dot" style="background-color:{safe_color}; margin-right:6px;"></span>{safe_title}</div>'
        f'<div class="lg-kpi-value">{safe_value}</div>'
        f'<div class="lg-kpi-sub">{safe_subtitle}</div>'
        f"</div>"
    )


def render_alert_card(
    rule_label: str,
    severity: str,
    summary: str,
    vouchers_text: str,
    rows_text: str,
) -> str:
    """渲染极简无外框风险告警行 HTML（全量 html.escape 防 XSS）。"""
    sev_key = severity if severity in ("high", "medium", "clean") else "medium"
    badge_class = f"lg-badge-{sev_key}"
    dot_color = get_severity_dot(sev_key)
    badge_text = get_severity_label(sev_key)

    safe_rule = html.escape(str(rule_label))
    safe_summary = html.escape(str(summary))
    safe_vouchers = html.escape(str(vouchers_text))
    safe_rows = html.escape(str(rows_text))

    return (
        f'<div class="lg-alert-card">'
        f'<div class="lg-alert-head">'
        f'<span class="lg-status-dot" style="background-color:{dot_color};"></span>'
        f'<span class="lg-alert-rule">{safe_rule}</span>'
        f'<span class="lg-badge {badge_class}">{badge_text}</span>'
        f"</div>"
        f'<div class="lg-alert-summary">{safe_summary}</div>'
        f'<div class="lg-alert-meta">凭证：{safe_vouchers} &nbsp;·&nbsp; 行号：{safe_rows}</div>'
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
    """渲染极简白底空状态引导。"""
    return """
    <div class="lg-empty-hero">
        <div class="lg-empty-kicker">LedgerGuard Analytics</div>
        <div class="lg-empty-title">财务费用流水审计与风险分析</div>
        <div class="lg-empty-desc">
            上传企业报销流水 CSV，系统将在秒级内完成数据清洗隔离、重复报销、疑似拆单与 IQR 大额异常检测，并支持生成带凭证溯源的 AI 管理层简报。
        </div>
        <div class="lg-steps-grid">
            <div class="lg-step-item">
                <div class="lg-step-num">01</div>
                <div class="lg-step-title">接入账本 CSV</div>
                <div class="lg-step-desc">在左侧上传表格，或直接点击「加载演示账单」体验真实排查流程。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">02</div>
                <div class="lg-step-title">多维分析与下钻</div>
                <div class="lg-step-desc">查看部门分布、风险热力矩阵与逐笔告警，导出被隔离的脏数据。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">03</div>
                <div class="lg-step-title">可溯源风险简报</div>
                <div class="lg-step-desc">一键生成管理层中文简报，右侧同步核对凭证号与原始行号。</div>
            </div>
        </div>
    </div>
    """
