"""LedgerGuard 极简大留白企业白底视觉系统与防 XSS 组件渲染器。

设计核心：
- 呼吸感优先：大留白、每行最多 2 栏图表、标题与副标题极简克制。
- 严格统一语义配色：
  - 正常 / 合规 / 主交互：钴蓝 `#1A56FF`、深石板灰 `#0F172A`
  - 高风险：警示玫红 `#E11D48`（浅红底 `#FFF1F2`）
  - 中风险：琥珀黄 `#D97706`（浅黄底 `#FFFBEB`）
  - 未见异常 / 在线：翡翠绿 `#059669`（浅绿底 `#ECFDF5`）
  - 低于重要性水平：中性浅灰 `#64748B`（浅灰底 `#F1F5F9`）
"""

from __future__ import annotations

import html

RULE_META_MAP: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复报销", "high"),
    "amount_outliers": ("大额异常波动", "high"),
    "keyword_red_flags": ("摘要异常关键词", "high"),
    "split_approvals": ("同日拆分规避审批", "medium"),
    "split_approvals_window": ("跨日拆单", "medium"),
    "timing_anomalies": ("非工作日及截止期异常", "medium"),
}

SEVERITY_COLOR_MAP: dict[str, str] = {
    "high": "#E11D48",
    "medium": "#D97706",
    "clean": "#059669",
    "denoised": "#64748B",
}

SEVERITY_LABEL_MAP: dict[str, str] = {
    "high": "高风险",
    "medium": "中风险",
    "clean": "未见异常",
    "denoised": "低于重要性水平",
}


def get_rule_meta(rule_name: str) -> tuple[str, str]:
    """返回 (中文规则名, 风险等级)；未知规则默认中风险。"""
    return RULE_META_MAP.get(rule_name, (rule_name or "未分类事项", "medium"))


def get_severity_color(severity: str) -> str:
    return SEVERITY_COLOR_MAP.get(severity, "#D97706")


def get_severity_label(severity: str) -> str:
    return SEVERITY_LABEL_MAP.get(severity, "中风险")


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
    [data-testid="stAppViewContainer"] {
        background-color: #FCFDFE;
        background-image:
            linear-gradient(to right, rgba(148, 163, 184, 0.065) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(148, 163, 184, 0.055) 1px, transparent 1px);
        background-size: 72px 72px, 100% 24px;
    }
    header[data-testid="stHeader"] {
        background-color: transparent !important;
        height: 2rem !important;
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

    /* 精致紧凑侧边栏（瑞士建筑账本磨砂分栏） */
    section[data-testid="stSidebar"] {
        background-color: rgba(248, 250, 252, 0.94);
        backdrop-filter: blur(8px);
        -webkit-backdrop-filter: blur(8px);
        border-right: 1px solid #E2E8F0;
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
        width: 34px;
        height: 34px;
        border-radius: 9px;
        background: linear-gradient(145deg, #27344A 0%, #0F172A 55%, #050914 100%);
        border: 1.5px solid #CBD5E1;
        box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.22), 0 4px 10px -2px rgba(15, 23, 42, 0.24);
        color: #F8FAFC;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        font-family: Georgia, "Times New Roman", "Songti SC", serif;
        font-size: 0.86rem;
        font-weight: 700;
        letter-spacing: -0.04em;
        flex-shrink: 0;
    }
    .lg-brand-name {
        font-family: Georgia, "Times New Roman", "Palatino Linotype", "Songti SC", serif;
        font-size: 1.08rem;
        font-weight: 700;
        color: #0A0F1C;
        letter-spacing: -0.02em;
        line-height: 1.15;
    }
    .lg-brand-sub { font-size: 0.72rem; color: #475569; letter-spacing: 0.06em; margin-top: 0.12rem; }

    /* 页头（高定衬线 + 钴蓝精密竖线） */
    .lg-page-title {
        font-family: Georgia, "Times New Roman", "Palatino Linotype", "Songti SC", serif;
        font-size: 1.58rem;
        font-weight: 700;
        color: #0A0F1C;
        letter-spacing: -0.02em;
        line-height: 1.22;
        border-left: 3px solid #1A56FF;
        padding-left: 0.7rem;
    }
    .lg-page-meta {
        font-size: 0.82rem;
        color: #64748B;
        margin-top: 0.25rem;
    }

    /* 板块标题（允许窄屏自然换行，避免碰撞） */
    .lg-widget-head {
        display: flex;
        justify-content: space-between;
        align-items: baseline;
        flex-wrap: wrap;
        gap: 0.45rem;
        margin-bottom: 0.65rem;
    }
    .lg-widget-title {
        font-size: 0.98rem;
        font-weight: 700;
        color: #0A0F1C;
        border-left: 2.5px solid #1A56FF;
        padding-left: 0.52rem;
        letter-spacing: -0.01em;
    }
    .lg-widget-sub {
        font-size: 0.82rem;
        color: #475569;
    }

    /* 瑞士银行级纯排版账本指标（去圆角盒、去粗顶条、去阴影，只留极细刻度线） */
    .lg-kpi-card {
        background: transparent;
        border: none;
        border-right: 1px solid #E2E8F0;
        border-bottom: 1px solid #CBD5E1;
        border-radius: 0;
        padding: 0.35rem 1.1rem 0.65rem 0.15rem;
        min-height: 70px;
        display: flex;
        flex-direction: column;
        justify-content: flex-end;
        box-shadow: none;
    }
    .lg-kpi-card:hover {
        border-bottom-color: #0F172A;
    }
    .lg-kpi-head {
        display: flex;
        align-items: center;
        margin-bottom: 0.28rem;
    }
    .lg-kpi-title {
        font-size: 0.86rem;
        font-weight: 600;
        color: #334155;
        line-height: 1.3;
    }
    .lg-kpi-value {
        font-size: clamp(1.18rem, 1.5vw, 1.65rem);
        font-weight: 800;
        color: #0F172A;
        letter-spacing: -0.025em;
        font-variant-numeric: tabular-nums;
        line-height: 1.18;
        white-space: nowrap;
        margin-bottom: 0.05rem;
    }
    .lg-kpi-sub {
        font-size: 0.82rem;
        color: #475569;
        font-variant-numeric: tabular-nums;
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

    /* 重点关注审计疑点 Top 3（极简无框清单行） */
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

    /* 空状态：方向 C — 瑞士建筑账本 × 光学玻璃折射（纯 CSS/SVG 矢量超清，零外网依赖） */
    .lg-empty-hero {
        position: relative;
        min-height: 66vh;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        text-align: center;
        padding: 3.5rem 2rem 1.8rem 2rem;
        border-radius: 16px;
        overflow: hidden;
        background-color: #FCFDFE;
        background-image:
            radial-gradient(ellipse 68% 64% at 50% 48%, rgba(252, 253, 254, 0.08) 0%, rgba(255, 255, 255, 0.92) 78%, #FFFFFF 100%),
            linear-gradient(to right, rgba(148, 163, 184, 0.14) 1px, transparent 1px),
            linear-gradient(to bottom, rgba(148, 163, 184, 0.12) 1px, transparent 1px);
        background-size: 100% 100%, 72px 72px, 100% 18px;
    }
    .lg-c-edge-left, .lg-c-edge-right {
        position: absolute;
        top: 50%;
        transform: translateY(-50%);
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        font-size: 0.68rem;
        letter-spacing: 0.14em;
        color: #94A3B8;
        pointer-events: none;
        display: flex;
        align-items: center;
        gap: 0.45rem;
    }
    .lg-c-edge-left { left: 1.5rem; }
    .lg-c-edge-right { right: 1.5rem; }
    .lg-c-cross {
        width: 11px;
        height: 11px;
        position: relative;
        opacity: 0.6;
    }
    .lg-c-cross::before, .lg-c-cross::after {
        content: "";
        position: absolute;
        background: #94A3B8;
    }
    .lg-c-cross::before { left: 5px; top: 0; width: 1px; height: 11px; }
    .lg-c-cross::after { top: 5px; left: 0; width: 11px; height: 1px; }
    .lg-c-stage {
        position: relative;
        width: 240px;
        height: 148px;
        display: flex;
        align-items: center;
        justify-content: center;
        margin-bottom: 1.4rem;
    }
    .lg-c-prism {
        position: absolute;
        width: 184px;
        height: 92px;
        border-radius: 10px;
        transform: rotate(-28deg);
        background: linear-gradient(135deg, rgba(255, 255, 255, 0.86) 0%, rgba(226, 232, 240, 0.34) 48%, rgba(255, 255, 255, 0.72) 100%);
        border: 1px solid rgba(148, 163, 184, 0.38);
        backdrop-filter: blur(8px);
        -webkit-backdrop-filter: blur(8px);
        box-shadow:
            inset 0 1px 0 rgba(255, 255, 255, 0.95),
            inset 0 -1px 0 rgba(148, 163, 184, 0.25),
            0 18px 40px -10px rgba(15, 23, 42, 0.14),
            -10px 14px 26px -12px rgba(26, 86, 255, 0.12);
    }
    .lg-c-seal {
        position: relative;
        z-index: 2;
        width: 84px;
        height: 84px;
        border-radius: 20px;
        background: linear-gradient(145deg, #27344A 0%, #0F172A 52%, #050914 100%);
        display: flex;
        align-items: center;
        justify-content: center;
        border: 3px solid #E2E8F0;
        box-shadow:
            inset 0 1.5px 0 rgba(255, 255, 255, 0.22),
            0 1px 0 rgba(15, 23, 42, 0.22),
            0 18px 34px -8px rgba(15, 23, 42, 0.32);
        font-family: Georgia, "Times New Roman", "Songti SC", serif;
        color: #F8FAFC;
        transition: transform 0.3s ease;
    }
    .lg-c-seal:hover { transform: translateY(-3px) scale(1.03); }
    .lg-c-l { font-size: 2.35rem; font-weight: 700; line-height: 1; margin-right: -0.22rem; transform: translateY(-4px); }
    .lg-c-g { font-size: 2.35rem; font-weight: 700; line-height: 1; transform: translateY(6px); opacity: 0.92; }
    .lg-empty-title {
        font-family: Georgia, "Times New Roman", "Palatino Linotype", "Songti SC", serif;
        font-size: clamp(2.85rem, 4.8vw, 3.85rem);
        font-weight: 700;
        color: #0A0F1C;
        letter-spacing: -0.025em;
        line-height: 1.08;
        margin-bottom: 0.65rem;
    }
    .lg-empty-sub {
        display: inline-flex;
        align-items: center;
        gap: 0.65rem;
        font-size: 1rem;
        font-weight: 500;
        color: #334155;
        letter-spacing: 0.14em;
        margin-bottom: 0.4rem;
    }
    .lg-c-tick {
        display: inline-block;
        width: 2.5px;
        height: 1.15em;
        background-color: #1A56FF;
        border-radius: 2px;
    }
    .lg-empty-formats {
        font-size: 0.76rem;
        color: #64748B;
        letter-spacing: 0.12em;
        text-align: center;
        margin-top: 0.35rem;
    }

    /* 按钮（瑞士建筑锐利平直矩形，去气泡胶囊与膨胀阴影） */
    .stButton > button[kind="primary"] {
        background: #0A0F1C !important;
        color: #F8FAFC !important;
        border: 1px solid #0A0F1C !important;
        border-radius: 4px !important;
        font-weight: 600 !important;
        font-size: 0.83rem !important;
        letter-spacing: 0.03em !important;
        padding: 0.46rem 1.05rem !important;
        box-shadow: none !important;
        transition: background-color 0.15s ease, border-color 0.15s ease !important;
    }
    .stButton > button[kind="primary"]:hover {
        background: #1E293B !important;
        border-color: #1E293B !important;
        transform: none !important;
        box-shadow: none !important;
    }
    .stButton > button[kind="secondary"] {
        background-color: transparent !important;
        color: #0A0F1C !important;
        border: 1px solid #CBD5E1 !important;
        border-radius: 4px !important;
        font-weight: 600 !important;
        font-size: 0.83rem !important;
        letter-spacing: 0.02em !important;
        box-shadow: none !important;
    }
    .stButton > button[kind="secondary"]:hover {
        border-color: #0A0F1C !important;
        background-color: rgba(15, 23, 42, 0.03) !important;
    }
    .stDownloadButton > button {
        background-color: transparent !important;
        color: #0A0F1C !important;
        border: 1px solid #CBD5E1 !important;
        border-radius: 4px !important;
        font-weight: 600 !important;
        font-size: 0.82rem !important;
        letter-spacing: 0.02em !important;
        box-shadow: none !important;
    }
    .stDownloadButton > button:hover {
        border-color: #0A0F1C !important;
        background-color: rgba(15, 23, 42, 0.03) !important;
    }

    /* 边框容器统一光学玻璃细线质感 */
    [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: rgba(255, 255, 255, 0.92) !important;
        border-color: #E2E8F0 !important;
        border-radius: 12px !important;
        box-shadow: 0 4px 18px -8px rgba(15, 23, 42, 0.08) !important;
    }

    /* 顶栏 Tab（钴蓝精密高亮） */
    button[data-baseweb="tab"] {
        font-size: 0.88rem !important;
        font-weight: 500 !important;
        color: #64748B !important;
        padding: 0.6rem 1.05rem !important;
        letter-spacing: 0.02em !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] {
        color: #0A0F1C !important;
        font-weight: 700 !important;
    }
    [data-baseweb="tab-highlight"] {
        background-color: #1A56FF !important;
        height: 2px !important;
    }

    /* v3.5 白盒标签与 N 对 1 合并付款流向卡 */
    .lg-explain-pill {
        display: inline-block;
        font-size: 0.76rem;
        color: #1A56FF;
        background-color: #EFF6FF;
        border: 1px solid #BFDBFE;
        border-radius: 6px;
        padding: 0.16rem 0.52rem;
        margin: 0.18rem 0.32rem 0.12rem 0;
    }
    .lg-flow-card {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 1rem;
        background-color: #FAFBFD;
        border: 1px solid #E5E7EB;
        border-radius: 10px;
        padding: 0.8rem 1.05rem;
        margin-bottom: 0.55rem;
        flex-wrap: wrap;
    }
    .lg-flow-left { flex: 1.4; min-width: 220px; }
    .lg-flow-mid {
        flex: 0.7;
        min-width: 110px;
        text-align: center;
        font-size: 0.78rem;
        color: #1A56FF;
        font-weight: 600;
    }
    .lg-flow-right {
        flex: 1.1;
        min-width: 190px;
        text-align: right;
    }
    .lg-flow-exp-row {
        font-size: 0.82rem;
        color: #334155;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        line-height: 1.6;
    }

    /* 正式内部审计报告纸张排版（限定作用域：仅作用于含 .lg-memo-header 的报告容器） */
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) {
        background-color: #FFFFFF !important;
        border: 1px solid #E2E8F0 !important;
        border-radius: 10px !important;
        padding: 1.35rem 1.65rem 1.15rem 1.65rem !important;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.03) !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) h1,
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) h2,
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) h3 {
        font-size: 1.02rem !important;
        font-weight: 700 !important;
        color: #0F172A !important;
        margin-top: 1.1rem !important;
        margin-bottom: 0.45rem !important;
        line-height: 1.4 !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) h4 {
        font-size: 0.96rem !important;
        font-weight: 700 !important;
        color: #0F172A !important;
        padding-left: 0.55rem !important;
        border-left: 3px solid #0F172A !important;
        margin-top: 1.25rem !important;
        margin-bottom: 0.5rem !important;
        line-height: 1.35 !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) p,
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) li {
        font-size: 0.89rem !important;
        color: #334155 !important;
        line-height: 1.78 !important;
        margin-bottom: 0.42rem !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) table {
        width: 100% !important;
        border-collapse: collapse !important;
        margin: 0.65rem 0 0.95rem 0 !important;
        font-size: 0.83rem !important;
        font-variant-numeric: tabular-nums !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) th {
        background-color: #F8FAFC !important;
        color: #0F172A !important;
        font-weight: 700 !important;
        text-align: left !important;
        padding: 0.48rem 0.65rem !important;
        border-top: 1px solid #E2E8F0 !important;
        border-bottom: 1px solid #CBD5E1 !important;
    }
    [data-testid="stVerticalBlockBorderWrapper"]:has(.lg-memo-header) td {
        color: #334155 !important;
        padding: 0.44rem 0.65rem !important;
        border-bottom: 1px solid #F1F5F9 !important;
    }
    .lg-memo-header { margin-bottom: 0.95rem; }
    .lg-memo-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 0.75rem;
        flex-wrap: wrap;
        margin-bottom: 0.55rem;
    }
    .lg-memo-title {
        font-size: 1.18rem;
        font-weight: 750;
        color: #0F172A;
        letter-spacing: -0.01em;
        line-height: 1.3;
    }
    .lg-memo-meta {
        background-color: #F8FAFC;
        border-top: 1px solid #E2E8F0;
        border-bottom: 1px solid #E2E8F0;
        padding: 0.42rem 0.7rem;
        font-size: 0.76rem;
        color: #475569;
        line-height: 1.5;
    }
    .lg-memo-footer {
        margin-top: 1.25rem;
        padding-top: 0.65rem;
        border-top: 1px solid #E2E8F0;
        font-size: 0.76rem;
        color: #64748B;
    }
    .lg-ev-group { margin-bottom: 1.05rem; }
    .lg-ev-group-head {
        display: flex;
        align-items: center;
        gap: 0.42rem;
        font-size: 0.84rem;
        font-weight: 700;
        color: #0F172A;
        padding-bottom: 0.32rem;
        border-bottom: 1px solid #E2E8F0;
        margin-bottom: 0.1rem;
    }
    .lg-ev-dot {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        display: inline-block;
        flex-shrink: 0;
    }
    .lg-ev-row {
        padding: 0.48rem 0.15rem;
        border-bottom: 1px solid #F1F5F9;
    }
    .lg-ev-row-sum {
        font-size: 0.8rem;
        color: #334155;
        line-height: 1.48;
    }
    .lg-ev-row-ref {
        font-size: 0.73rem;
        color: #64748B;
        font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
        margin-top: 0.16rem;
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
        "PENDING": ("待复核", "#64748B"),
        "CONFIRMED": ("确认为审计发现", "#E11D48"),
        "FALSE_POSITIVE": ("排除疑点", "#475569"),
    }
    rev_label, rev_color = review_style_map.get(
        str(review_status or "PENDING"), ("待复核", "#64748B")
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
    """渲染极简无框「重点关注审计疑点 Top 3」清单行（全量 html.escape 防 XSS）。"""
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
    """渲染方向 C：瑞士建筑账本 × 光学玻璃折射封面（零前导 4 空格缩进）。"""
    return (
        '<div class="lg-empty-hero">'
        '<div class="lg-c-edge-left"><span class="lg-c-cross"></span><span>00.418 / AUDIT</span></div>'
        '<div class="lg-c-edge-right"><span>REF 09-A</span><span class="lg-c-cross"></span></div>'
        '<div class="lg-c-stage">'
        '<div class="lg-c-prism"></div>'
        '<div class="lg-c-seal"><span class="lg-c-l">L</span><span class="lg-c-g">G</span></div>'
        '</div>'
        '<div class="lg-empty-title">LedgerGuard</div>'
        '<div class="lg-empty-sub"><span class="lg-c-tick"></span><span>内部审计作业工作台</span></div>'
        '</div>'
    )


def render_consolidated_group_card(group: dict[str, Any]) -> str:
    """渲染 N 对 1 合并付款核销视觉流向卡片（全量 html.escape 防 XSS）。"""
    safe_party = html.escape(str(group.get("counterparty", "—")))
    safe_btx = html.escape(str(group.get("bank_tx_id", "—")))
    safe_tx_date = html.escape(str(group.get("tx_date", "—")))
    bundle_size = int(group.get("bundle_size", len(group.get("expenses") or [])))
    bank_total = html.escape(f"¥{group.get('total_bank_amount', '0.00')}")
    diff_val = group.get("total_diff_amount")
    diff_text = f"尾差 ¥{html.escape(str(diff_val))}" if diff_val and str(diff_val) not in ("0", "0.00") else "零尾差精准平衡"

    exp_rows_html = "".join(
        f'<div class="lg-flow-exp-row">'
        f'{html.escape(str(e.get("voucher_id", "—")))} · {html.escape(str(e.get("expense_date", "—")))} · '
        f'<b>¥{html.escape(str(e.get("book_amount", "0.00")))}</b></div>'
        for e in (group.get("expenses") or [])
    )

    return (
        f'<div class="lg-flow-card">'
        f'<div class="lg-flow-left">{exp_rows_html}</div>'
        f'<div class="lg-flow-mid">合并 {bundle_size} 笔 ──→<br>'
        f'<span style="font-size:0.72rem;color:#64748B;font-weight:500;">{diff_text}</span></div>'
        f'<div class="lg-flow-right">'
        f'<div style="font-size:0.96rem;font-weight:750;color:#0F172A;font-variant-numeric:tabular-nums;">{bank_total}</div>'
        f'<div style="font-size:0.78rem;color:#475569;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;">{safe_btx} · {safe_tx_date}</div>'
        f'<div style="font-size:0.76rem;color:#64748B;">{safe_party}</div>'
        f'</div></div>'
    )


def render_memo_header(
    batch_id: int,
    source_file: str,
    model_name: str,
    human_ts: str,
    verification: dict[str, Any] | None = None,
) -> str:
    """渲染正式内审报告公文页眉与紧凑核对状态微徽章（全量 html.escape 防 XSS）。"""
    year = (str(human_ts or "")[:4]) if len(str(human_ts or "")) >= 4 and str(human_ts)[:4].isdigit() else "2026"
    report_no = f"LG-IA-{year}-{int(batch_id):04d}"

    badge_html = ""
    if isinstance(verification, dict):
        v_status = str(verification.get("status", "PASSED"))
        v_cnt = int(verification.get("checked_vouchers_count", 0))
        a_cnt = int(verification.get("checked_amounts_count", 0))
        stats_short = f"核验 {v_cnt} 凭证 · {a_cnt} 金额"
        if v_status == "PASSED":
            badge_html = f'<span class="lg-badge lg-badge-clean">✓ 报告数据与审计底稿交叉核对一致 · {html.escape(stats_short)}</span>'
        elif v_status == "CORRECTED":
            badge_html = f'<span class="lg-badge lg-badge-medium">↺ 交叉复核已自动修正初稿数据偏差 · {html.escape(stats_short)}</span>'
        elif v_status == "FLAGGED":
            badge_html = '<span class="lg-badge lg-badge-high">⚠ 存在与审计底稿不一致的表述，请复核确认</span>'

    safe_file = html.escape(str(source_file or "—"))
    _ = model_name  # 保留参数签名向后兼容，抬头不暴露底层模型代号
    safe_ts = html.escape(str(human_ts or "—"))

    return (
        f'<div class="lg-memo-header">'
        f'<div class="lg-memo-top">'
        f'<span class="lg-memo-title">关于费用报销流水（批次 #{int(batch_id)}）的专项内部审计报告</span>'
        f"{badge_html}"
        f"</div>"
        f'<div class="lg-memo-meta">'
        f'报告编号 <b>{html.escape(report_no)}</b> &nbsp;｜&nbsp; '
        f"审计对象 {safe_file} &nbsp;｜&nbsp; "
        f"出具时间 {safe_ts}"
        f"</div>"
        f"</div>"
    )


def render_grouped_evidence_list(evidence_refs: list[dict[str, Any]]) -> str:
    """按规则类型分组渲染极简无框支持性审计证据清单（高风险排前、全量 html.escape 防 XSS）。"""
    if not evidence_refs:
        return ""

    groups: dict[str, dict[str, Any]] = {}
    for ref in evidence_refs:
        rule_name = str(ref.get("rule_name", "unknown"))
        rule_label, severity = get_rule_meta(rule_name)
        if rule_name not in groups:
            groups[rule_name] = {
                "label": rule_label,
                "severity": severity,
                "items": [],
            }
        groups[rule_name]["items"].append(ref)

    sev_order = {"high": 0, "medium": 1}
    ordered_groups = sorted(
        groups.values(),
        key=lambda g: (sev_order.get(g["severity"], 1), -len(g["items"]), g["label"]),
    )

    sections: list[str] = []
    for grp in ordered_groups:
        dot_color = get_severity_color(grp["severity"])
        safe_label = html.escape(str(grp["label"]))
        count = len(grp["items"])

        rows_html_parts: list[str] = []
        for item in grp["items"]:
            safe_sum = html.escape(str(item.get("summary", "")))
            v_ids = [str(v) for v in item.get("voucher_ids") or []]
            r_nums = [int(r) for r in item.get("row_numbers") or []]
            v_txt = html.escape("、".join(v_ids)) if v_ids else "—"
            r_txt = html.escape("、".join(f"第{r}行" for r in r_nums)) if r_nums else "—"
            rows_html_parts.append(
                f'<div class="lg-ev-row">'
                f'<div class="lg-ev-row-sum">{safe_sum}</div>'
                f'<div class="lg-ev-row-ref">凭证 {v_txt} · {r_txt}</div>'
                f"</div>"
            )

        sections.append(
            f'<div class="lg-ev-group">'
            f'<div class="lg-ev-group-head">'
            f'<span class="lg-ev-dot" style="background:{dot_color};"></span>'
            f"<span>{safe_label}</span>"
            f'<span style="color:#64748B;font-weight:500;font-size:0.78rem;">· {count} 组</span>'
            f"</div>"
            f"{''.join(rows_html_parts)}"
            f"</div>"
        )

    return "".join(sections)


def render_big4_executive_strip(structured_report: dict[str, Any]) -> str:
    """渲染四大（PwC/KPMG）风格总体评级、风险积分与缺陷计数横幅（无 4 空格前导缩进，全量 html.escape）。"""
    es = structured_report.get("executive_summary") or {}
    rc = es.get("rating_counts") or {}
    overall_cn = html.escape(str(es.get("overall_rating") or "满意"))
    overall_en = html.escape(str(es.get("overall_rating_en") or "Satisfactory"))
    score = int(es.get("total_score", 0))

    if score >= 40:
        badge_bg, badge_fg, badge_bd = "#FFF1F2", "#BE123C", "#FECDD3"
    elif score >= 16:
        badge_bg, badge_fg, badge_bd = "#FFF1F2", "#E11D48", "#FECDD3"
    elif score >= 7:
        badge_bg, badge_fg, badge_bd = "#FFFBEB", "#D97706", "#FDE68A"
    else:
        badge_bg, badge_fg, badge_bd = "#ECFDF5", "#059669", "#A7F3D0"

    legal_amt = html.escape(str(es.get("legal_total_amount") or "0.00"))
    risk_amt = html.escape(str(es.get("dedup_risk_amount") or "0.00"))
    ratio = html.escape(str(es.get("risk_exposure_ratio") or "0.0%"))

    return (
        f'<div style="display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap;'
        f'background:#FAFBFD;border:1px solid #E2E8F0;border-radius:8px;padding:0.75rem 1rem;margin:0.55rem 0 0.85rem 0;">'
        f'<div>'
        f'<div style="font-size:0.74rem;color:#64748B;margin-bottom:0.2rem;">总体内部控制评级（综合风险积分）</div>'
        f'<div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap;">'
        f'<span style="background:{badge_bg};color:{badge_fg};border:1px solid {badge_bd};'
        f'border-radius:6px;padding:0.18rem 0.6rem;font-size:0.86rem;font-weight:700;">{overall_cn}</span>'
        f'<span style="font-size:0.78rem;color:#475569;">{overall_en} · {score} 分</span>'
        f'</div></div>'
        f'<div style="display:flex;gap:1.1rem;font-size:0.8rem;color:#334155;font-variant-numeric:tabular-nums;">'
        f'<span><b>Critical</b> {int(rc.get("critical", 0))}</span>'
        f'<span><b style="color:#E11D48;">High</b> {int(rc.get("high", 0))}</span>'
        f'<span><b style="color:#D97706;">Medium</b> {int(rc.get("medium", 0))}</span>'
        f'<span><b style="color:#64748B;">Low</b> {int(rc.get("low", 0))}</span>'
        f'</div>'
        f'<div style="text-align:right;font-size:0.82rem;color:#475569;font-variant-numeric:tabular-nums;">'
        f'总体金额 <b>¥{legal_amt}</b><br>例外金额 <b style="color:#E11D48;">¥{risk_amt}</b>（{ratio}）'
        f'</div></div>'
    )


def render_big4_finding_card(finding: dict[str, Any]) -> str:
    """渲染单条四大标准归并控制缺陷 Finding（4C 结构，无前导 4 空格缩进，全量 html.escape）。"""
    f_id = html.escape(str(finding.get("finding_id") or "F-01"))
    title = html.escape(str(finding.get("title") or ""))
    rating = html.escape(str(finding.get("rating") or "Medium"))
    score = int(finding.get("score", 0))
    control_area = html.escape(str(finding.get("control_area") or ""))
    group_cnt = int(finding.get("group_count", 0))
    voucher_cnt = int(finding.get("voucher_count", 0))
    ratio = html.escape(str(finding.get("sample_ratio_pct") or "—"))
    amt = html.escape(str(finding.get("total_finding_amount") or "0.00"))
    criteria = html.escape(str(finding.get("criteria") or ""))
    cause = html.escape(str(finding.get("cause") or ""))
    effect = html.escape(str(finding.get("effect") or ""))
    rec = html.escape(str(finding.get("recommendation") or ""))
    owner = html.escape(str(finding.get("owner") or "—"))
    due = html.escape(str(finding.get("due_date") or "—"))

    r_color = "#E11D48" if rating in ("High", "Critical") else ("#D97706" if rating == "Medium" else "#64748B")

    return (
        f'<div style="border-top:1px solid #E2E8F0;padding:0.85rem 0.1rem 0.55rem 0.1rem;margin-top:0.25rem;">'
        f'<div style="display:flex;justify-content:space-between;align-items:baseline;gap:0.6rem;flex-wrap:wrap;margin-bottom:0.3rem;">'
        f'<div><span style="font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-weight:750;color:#0F172A;margin-right:0.4rem;">{f_id}</span>'
        f'<span style="font-size:0.95rem;font-weight:700;color:#0F172A;">{title}</span>'
        f'<span style="color:{r_color};font-size:0.78rem;font-weight:700;margin-left:0.45rem;">· {rating} ({score}分)</span></div>'
        f'<span style="font-size:0.92rem;font-weight:750;color:#0F172A;font-variant-numeric:tabular-nums;">¥{amt}</span></div>'
        f'<div style="font-size:0.82rem;color:#475569;margin-bottom:0.45rem;">'
        f'控制领域：{control_area} &nbsp;｜&nbsp; 涉及 {group_cnt} 组 / {voucher_cnt} 张凭证（占比 {ratio}） &nbsp;｜&nbsp; 责任岗：{owner}（{due}）</div>'
        f'<div style="font-size:0.84rem;color:#334155;line-height:1.68;">'
        f'<div><b>标准（Criteria）：</b>{criteria}</div>'
        f'<div><b>成因（Cause）：</b>{cause}</div>'
        f'<div><b>影响（Consequence）：</b>{effect}</div>'
        f'<div><b>整改建议：</b>{rec}</div>'
        f'</div></div>'
    )
