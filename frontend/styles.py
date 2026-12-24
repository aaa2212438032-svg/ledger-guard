"""视觉系统与防 XSS HTML 组件渲染器（v0.5）。

安全规范：
- 所有传入渲染函数的动态业务文本均强制经过标准库 `html.escape()` 转义，彻底杜绝 XSS 注入。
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
    "high": "#F43F5E",
    "medium": "#F59E0B",
    "clean": "#10B981",
}

SEVERITY_LABEL_MAP: dict[str, str] = {
    "high": "高危",
    "medium": "中危",
    "clean": "正常",
}


def get_rule_meta(rule_name: str) -> tuple[str, str]:
    """返回 (中文规则名, 风险等级)；未知规则默认中危。"""
    return RULE_META_MAP.get(rule_name, (rule_name or "未知规则", "medium"))


def get_severity_color(severity: str) -> str:
    return SEVERITY_COLOR_MAP.get(severity, "#F59E0B")


def get_severity_label(severity: str) -> str:
    return SEVERITY_LABEL_MAP.get(severity, "中危")


def get_custom_css() -> str:
    """返回暗黑金融风控工作台的全局定制 CSS。"""
    return """
    <style>
    /* 隐藏 Streamlit 默认冗余按钮与页脚 */
    #MainMenu {visibility: hidden;}
    footer {visibility: hidden;}
    [data-testid="stDeployButton"] {display: none;}
    header [data-testid="stToolbar"] {right: 1rem;}

    /* 紧凑舒适的顶部留白 */
    .block-container {
        padding-top: 1.6rem !important;
        padding-bottom: 2.5rem !important;
        max-width: 1440px;
    }

    /* 侧边栏深空质感 */
    section[data-testid="stSidebar"] {
        background: linear-gradient(180deg, #0F172A 0%, #0B1120 100%);
        border-right: 1px solid rgba(148, 163, 184, 0.14);
    }

    /* 通用深空卡片 */
    .lg-card {
        background: linear-gradient(145deg, rgba(15, 23, 42, 0.96), rgba(11, 17, 32, 0.96));
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-radius: 14px;
        padding: 1.15rem 1.35rem;
        box-shadow: 0 10px 28px rgba(2, 6, 23, 0.42);
        margin-bottom: 0.9rem;
    }

    /* Hero 顶部状态栏 */
    .lg-hero {
        background: linear-gradient(120deg, rgba(15, 23, 42, 0.98) 0%, rgba(12, 34, 58, 0.92) 60%, rgba(15, 23, 42, 0.98) 100%);
        border: 1px solid rgba(56, 189, 248, 0.28);
        border-radius: 16px;
        padding: 1.25rem 1.6rem;
        margin-bottom: 1.1rem;
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 1rem;
        box-shadow: 0 12px 32px rgba(2, 6, 23, 0.5);
    }
    .lg-hero-title {
        font-size: 1.35rem;
        font-weight: 700;
        color: #F8FAFC;
        letter-spacing: 0.01em;
        margin-bottom: 0.3rem;
    }
    .lg-hero-sub {
        font-size: 0.88rem;
        color: #94A3B8;
    }

    /* KPI 指标卡（带顶部色条 + 悬停微动效） */
    .lg-kpi-card {
        background: linear-gradient(160deg, rgba(15, 23, 42, 0.98), rgba(11, 17, 32, 0.96));
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-top: 3px solid #38BDF8;
        border-radius: 14px;
        padding: 1.05rem 1.2rem;
        box-shadow: 0 8px 24px rgba(2, 6, 23, 0.4);
        transition: transform 0.2s ease, border-color 0.2s ease, box-shadow 0.2s ease;
        min-height: 118px;
    }
    .lg-kpi-card:hover {
        transform: translateY(-2px);
        box-shadow: 0 14px 32px rgba(56, 189, 248, 0.12);
    }
    .lg-kpi-title {
        font-size: 0.82rem;
        font-weight: 600;
        color: #94A3B8;
        letter-spacing: 0.03em;
        margin-bottom: 0.45rem;
    }
    .lg-kpi-value {
        font-size: 1.72rem;
        font-weight: 800;
        color: #F8FAFC;
        line-height: 1.15;
        font-variant-numeric: tabular-nums;
        margin-bottom: 0.4rem;
    }
    .lg-kpi-sub {
        font-size: 0.78rem;
        color: #64748B;
    }

    /* 风险等级徽章 */
    .lg-badge {
        display: inline-block;
        padding: 0.24rem 0.68rem;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 700;
        letter-spacing: 0.02em;
        white-space: nowrap;
    }
    .lg-badge-high {
        color: #FDA4AF;
        background: rgba(244, 63, 94, 0.18);
        border: 1px solid rgba(244, 63, 94, 0.45);
    }
    .lg-badge-medium {
        color: #FCD34D;
        background: rgba(245, 158, 11, 0.18);
        border: 1px solid rgba(245, 158, 11, 0.45);
    }
    .lg-badge-clean {
        color: #6EE7B7;
        background: rgba(16, 185, 129, 0.18);
        border: 1px solid rgba(16, 185, 129, 0.45);
    }

    /* 风险告警卡片 */
    .lg-alert-card {
        background: rgba(15, 23, 42, 0.92);
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-left: 4px solid #F59E0B;
        border-radius: 12px;
        padding: 0.95rem 1.15rem;
        margin-bottom: 0.55rem;
    }
    .lg-alert-head {
        display: flex;
        align-items: center;
        gap: 0.6rem;
        margin-bottom: 0.42rem;
        flex-wrap: wrap;
    }
    .lg-alert-rule {
        font-size: 0.9rem;
        font-weight: 700;
        color: #E2E8F0;
    }
    .lg-alert-summary {
        font-size: 0.93rem;
        color: #F8FAFC;
        line-height: 1.5;
        margin-bottom: 0.4rem;
    }
    .lg-alert-meta {
        font-size: 0.78rem;
        color: #94A3B8;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    /* AI 报告纸张容器 */
    .lg-report-box {
        background: linear-gradient(180deg, rgba(15, 23, 42, 0.98), rgba(11, 17, 32, 0.98));
        border: 1px solid rgba(56, 189, 248, 0.24);
        border-radius: 14px;
        padding: 1.15rem 1.35rem;
        margin-bottom: 0.75rem;
        box-shadow: 0 10px 28px rgba(2, 6, 23, 0.45);
    }
    .lg-report-meta {
        font-size: 0.78rem;
        color: #7DD3FC;
        margin-bottom: 0.35rem;
        font-weight: 600;
    }

    /* 溯源证据卡片 */
    .lg-evidence-card {
        background: rgba(15, 23, 42, 0.9);
        border: 1px solid rgba(148, 163, 184, 0.16);
        border-left: 3px solid #38BDF8;
        border-radius: 10px;
        padding: 0.78rem 0.95rem;
        margin-bottom: 0.65rem;
    }
    .lg-evidence-title {
        font-size: 0.82rem;
        font-weight: 700;
        color: #7DD3FC;
        margin-bottom: 0.25rem;
    }
    .lg-evidence-summary {
        font-size: 0.82rem;
        color: #E2E8F0;
        line-height: 1.45;
        margin-bottom: 0.3rem;
    }
    .lg-evidence-ref {
        font-size: 0.75rem;
        color: #94A3B8;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    }

    /* 空状态引导卡片 */
    .lg-empty-hero {
        background: linear-gradient(145deg, rgba(15, 23, 42, 0.96), rgba(12, 34, 58, 0.85));
        border: 1px dashed rgba(56, 189, 248, 0.38);
        border-radius: 18px;
        padding: 2.4rem 2.2rem;
        margin-top: 1.2rem;
        text-align: center;
    }
    .lg-steps-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 1rem;
        margin-top: 1.6rem;
        text-align: left;
    }
    .lg-step-item {
        background: rgba(11, 17, 32, 0.75);
        border: 1px solid rgba(148, 163, 184, 0.18);
        border-radius: 12px;
        padding: 1rem 1.1rem;
    }
    .lg-step-num {
        font-size: 0.75rem;
        font-weight: 700;
        color: #38BDF8;
        margin-bottom: 0.3rem;
    }
    .lg-step-title {
        font-size: 0.95rem;
        font-weight: 700;
        color: #F8FAFC;
        margin-bottom: 0.25rem;
    }
    .lg-step-desc {
        font-size: 0.8rem;
        color: #94A3B8;
        line-height: 1.45;
    }

    /* 优雅标签页样式 */
    button[data-baseweb="tab"] {
        font-size: 0.92rem !important;
        font-weight: 600 !important;
        padding: 0.65rem 1.1rem !important;
    }
    </style>
    """


def render_kpi_card(title: str, value: str, subtitle: str, accent_color: str = "#38BDF8") -> str:
    """渲染单张 KPI 指标卡 HTML（全量 html.escape 防 XSS）。"""
    safe_title = html.escape(str(title))
    safe_value = html.escape(str(value))
    safe_subtitle = html.escape(str(subtitle))
    safe_color = html.escape(str(accent_color))
    return (
        f'<div class="lg-kpi-card" style="border-top-color: {safe_color};">'
        f'<div class="lg-kpi-title">{safe_title}</div>'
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
    """渲染单条风险告警卡片 HTML（全量 html.escape 防 XSS）。"""
    sev_key = severity if severity in ("high", "medium", "clean") else "medium"
    badge_class = f"lg-badge-{sev_key}"
    border_color = get_severity_color(sev_key)
    badge_text = get_severity_label(sev_key)

    safe_rule = html.escape(str(rule_label))
    safe_summary = html.escape(str(summary))
    safe_vouchers = html.escape(str(vouchers_text))
    safe_rows = html.escape(str(rows_text))

    return (
        f'<div class="lg-alert-card" style="border-left-color: {border_color};">'
        f'<div class="lg-alert-head">'
        f'<span class="lg-badge {badge_class}">{badge_text}</span>'
        f'<span class="lg-alert-rule">{safe_rule}</span>'
        f"</div>"
        f'<div class="lg-alert-summary">{safe_summary}</div>'
        f'<div class="lg-alert-meta">凭证号：{safe_vouchers} &nbsp;|&nbsp; 原始行号：{safe_rows}</div>'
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
        f'<div class="lg-evidence-title">📌 {safe_rule}</div>'
        f'<div class="lg-evidence-summary">{safe_summary}</div>'
        f'<div class="lg-evidence-ref">凭证：{safe_vouchers} · 行号：{safe_rows}</div>'
        f"</div>"
    )


def render_empty_state() -> str:
    """渲染未加载任何批次时的 3 步审计流程引导大卡片。"""
    return """
    <div class="lg-empty-hero">
        <div style="font-size: 2.3rem; margin-bottom: 0.4rem;">🛡️</div>
        <div style="font-size: 1.45rem; font-weight: 800; color: #F8FAFC; margin-bottom: 0.45rem;">
            LedgerGuard 账本守卫 · 财务审计风控台
        </div>
        <div style="font-size: 0.92rem; color: #94A3B8; max-width: 640px; margin: 0 auto;">
            前后端分离架构：通过 REST API 完成数据清洗、重复报销、疑似拆单、IQR 大额异常尖峰检测与可溯源 AI 审计简报生成。
        </div>
        <div class="lg-steps-grid">
            <div class="lg-step-item">
                <div class="lg-step-num">STEP 01</div>
                <div class="lg-step-title">接入账本 CSV</div>
                <div class="lg-step-desc">在左侧上传企业费用流水 CSV，或直接点击「一键体验演示账单」走真实 API 排查。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">STEP 02</div>
                <div class="lg-step-title">下钻核查风险</div>
                <div class="lg-step-desc">在图表总览中定位高花费部门与高危规则，导出被隔离的脏数据表格供财务复核。</div>
            </div>
            <div class="lg-step-item">
                <div class="lg-step-num">STEP 03</div>
                <div class="lg-step-title">生成可溯源简报</div>
                <div class="lg-step-desc">一键调用大模型生成管理层中文风险简报，右栏同步锁定凭证号与行号证据清单。</div>
            </div>
        </div>
    </div>
    """
