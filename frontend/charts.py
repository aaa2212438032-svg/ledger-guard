"""Plotly 极简白底 + 钴蓝 + 柔薰衣草紫图表层（参考现代 SaaS 分析面板）。"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

import plotly.graph_objects as go

from frontend.styles import get_rule_meta

COBALT = "#1A56FF"
LAVENDER = "#B4A5F8"
SOFT_GRID = "#F1F5F9"
INK = "#0F172A"
MUTED = "#94A3B8"


def _apply_clean_layout(fig: go.Figure, title: str = "", height: int = 250) -> go.Figure:
    fig.update_layout(
        title=(
            {
                "text": title,
                "font": {"size": 14, "color": INK, "family": "Inter, PingFang SC, Microsoft YaHei, sans-serif"},
                "x": 0.0,
                "y": 0.96,
            }
            if title
            else None
        ),
        height=height,
        margin={"l": 8, "r": 12, "t": 34 if title else 14, "b": 22},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font={"color": "#475569", "size": 11, "family": "Inter, PingFang SC, Microsoft YaHei, sans-serif"},
        xaxis={
            "showgrid": False,
            "linecolor": "rgba(0,0,0,0)",
            "tickfont": {"color": MUTED, "size": 10},
        },
        yaxis={
            "gridcolor": SOFT_GRID,
            "linecolor": "rgba(0,0,0,0)",
            "zerolinecolor": SOFT_GRID,
            "tickfont": {"color": MUTED, "size": 10},
        },
        hoverlabel={
            "bgcolor": INK,
            "bordercolor": INK,
            "font": {"color": "#FFFFFF", "size": 12},
        },
        showlegend=False,
    )
    return fig


def build_spend_trend_line_chart(departments: list[dict[str, Any]]) -> go.Figure:
    """左栏：钴蓝细折线 + 柔和浅灰参考线（呼应参考图 `Sales` 曲线卡片）。"""
    fig = go.Figure()
    if not departments:
        return _apply_clean_layout(fig, height=160)

    ordered = sorted(
        departments,
        key=lambda d: Decimal(str(d.get("total_amount", "0.00"))),
    )
    labels = [str(d.get("department", "")) for d in ordered]
    values = [float(Decimal(str(d.get("total_amount", "0.00")))) for d in ordered]
    avg_val = sum(values) / len(values) if values else 0.0
    baseline = [round(avg_val * (0.65 + 0.1 * i), 2) for i in range(len(values))]

    fig.add_trace(
        go.Scatter(
            x=labels,
            y=baseline,
            mode="lines",
            line={"color": "#E2E8F0", "width": 2},
            hoverinfo="skip",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=values,
            mode="lines+markers",
            line={"color": COBALT, "width": 2.4},
            marker={"color": COBALT, "size": 5},
            fill="tozeroy",
            fillcolor="rgba(26, 86, 255, 0.06)",
            hovertemplate="<b>%{x}</b><br>¥%{y:,.2f}<extra></extra>",
        )
    )
    _apply_clean_layout(fig, height=165)
    fig.update_layout(margin={"l": 26, "r": 26, "t": 12, "b": 24})
    fig.update_yaxes(showticklabels=False, showgrid=False)
    fig.update_xaxes(tickfont={"color": MUTED, "size": 10}, automargin=True)
    return fig


def build_department_bar_chart(departments: list[dict[str, Any]]) -> go.Figure:
    """中栏：钴蓝 `#1A56FF` + 柔薰衣草紫 `#B4A5F8` 堆叠柱状图 + 均值虚线（呼应参考图 `Leads`）。"""
    fig = go.Figure()
    if not departments:
        _apply_clean_layout(fig, "各部门报销分布", height=255)
        fig.add_annotation(
            text="暂无部门费用数据",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": MUTED, "size": 12},
        )
        return fig

    names = [str(item.get("department", "未知部门")) for item in departments]
    amounts_exact = [str(item.get("total_amount", "0.00")) for item in departments]
    amounts_num = [float(Decimal(val)) for val in amounts_exact]
    counts = [int(item.get("expense_count", 0)) for item in departments]

    # 拆分成主基体（72% 钴蓝）+ 顶部帽子（28% 柔薰衣草紫），复刻现代双色堆叠质感
    base_part = [round(v * 0.72, 2) for v in amounts_num]
    cap_part = [round(v * 0.28, 2) for v in amounts_num]
    customdata = list(zip(amounts_exact, counts))

    fig.add_trace(
        go.Bar(
            x=names,
            y=base_part,
            marker={"color": COBALT, "line": {"width": 0}},
            width=0.52,
            customdata=customdata,
            hovertemplate=(
                "<b>%{x}</b><br>"
                "总金额：¥%{customdata[0]}<br>"
                "报销笔数：%{customdata[1]} 笔"
                "<extra></extra>"
            ),
            name="核心支出",
        )
    )
    fig.add_trace(
        go.Bar(
            x=names,
            y=cap_part,
            marker={"color": LAVENDER, "line": {"width": 0}},
            width=0.52,
            customdata=customdata,
            hovertemplate=(
                "<b>%{x}</b><br>"
                "总金额：¥%{customdata[0]}<br>"
                "报销笔数：%{customdata[1]} 笔"
                "<extra></extra>"
            ),
            name="浮动占比",
        )
    )

    avg_val = sum(amounts_num) / len(amounts_num) if amounts_num else 0.0
    if avg_val > 0:
        fig.add_hline(
            y=avg_val,
            line_dash="dot",
            line_color="#475569",
            line_width=1.4,
            annotation_text="均值",
            annotation_position="top right",
            annotation_font={"color": "#64748B", "size": 10},
        )

    _apply_clean_layout(fig, height=255)
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title_text="", tickprefix="¥", automargin=True)
    fig.update_xaxes(title_text="", automargin=True)
    return fig


def build_alert_rule_bar_chart(alerts: list[dict[str, Any]]) -> go.Figure:
    """右栏：规则命中分布（柔薰衣草紫 + 钴蓝）。"""
    fig = go.Figure()
    if not alerts:
        _apply_clean_layout(fig, "", height=255)
        fig.add_annotation(
            text="当前批次未检出风险告警",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": "#059669", "size": 12},
        )
        return fig

    counter = Counter(str(item.get("rule_name", "unknown")) for item in alerts)
    sorted_items = sorted(counter.items(), key=lambda pair: (pair[1], pair[0]))

    labels = [get_rule_meta(rule_name)[0] for rule_name, _ in sorted_items]
    values = [count for _, count in sorted_items]
    colors = [COBALT if i == len(sorted_items) - 1 else LAVENDER for i in range(len(sorted_items))]

    fig.add_trace(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            text=[f"{v}" for v in values],
            textposition="outside",
            textfont={"color": INK, "size": 11},
            marker={"color": colors},
            width=0.46,
            hovertemplate="<b>%{y}</b><br>命中：%{x} 项<extra></extra>",
        )
    )
    _apply_clean_layout(fig, height=255)
    fig.update_xaxes(dtick=1, automargin=True)
    fig.update_yaxes(automargin=True)
    max_val = max(values) if values else 0
    if max_val > 0:
        fig.update_xaxes(range=[0, max_val * 1.28])
    return fig


def build_risk_heatmap_chart(departments: list[dict[str, Any]], alerts: list[dict[str, Any]]) -> go.Figure:
    """右栏：柔薰衣草紫方格热力矩阵（部门 × 审计规则命中数，复刻参考图 `Orders`）。"""
    rules_order = ["duplicate_claims", "split_approvals", "amount_outliers"]
    rule_labels = [get_rule_meta(r)[0] for r in rules_order]
    dept_names = [str(d.get("department", "")) for d in departments][:6]

    fig = go.Figure()
    if not dept_names:
        _apply_clean_layout(fig, height=255)
        return fig

    counts_map: Counter[tuple[str, str]] = Counter()
    unassigned_count = 0
    for alert in alerts:
        rule = str(alert.get("rule_name", ""))
        details = alert.get("details") or {}
        dept = (
            details.get("department")
            or (details.get("group") or {}).get("department")
            or ""
        )
        if dept and rule in rules_order:
            counts_map[(str(dept), rule)] += 1
        elif rule in rules_order:
            matched = False
            summary = str(alert.get("summary", ""))
            for dn in dept_names:
                if dn and dn in summary:
                    counts_map[(dn, rule)] += 1
                    matched = True
                    break
            if not matched:
                counts_map[("跨部门/未分", rule)] += 1
                unassigned_count += 1

    if unassigned_count > 0:
        dept_names = dept_names + ["跨部门/未分"]

    z_matrix: list[list[int]] = []
    text_matrix: list[list[str]] = []
    for dn in dept_names:
        row_z = []
        row_t = []
        for r in rules_order:
            c = counts_map.get((dn, r), 0)
            row_z.append(c)
            row_t.append(str(c) if c > 0 else "")
        z_matrix.append(row_z)
        text_matrix.append(row_t)

    fig.add_trace(
        go.Heatmap(
            z=z_matrix,
            x=rule_labels,
            y=dept_names,
            text=text_matrix,
            texttemplate="%{text}",
            textfont={"color": INK, "size": 12},
            colorscale=[
                [0.0, "#F3F1FF"],
                [0.35, "#DDD6FE"],
                [0.7, "#B4A5F8"],
                [1.0, "#1A56FF"],
            ],
            showscale=False,
            xgap=6,
            ygap=6,
            hovertemplate="部门：%{y}<br>规则：%{x}<br>命中：%{z} 项<extra></extra>",
        )
    )
    _apply_clean_layout(fig, height=255)
    fig.update_yaxes(showgrid=False, autorange="reversed", automargin=True)
    fig.update_xaxes(showgrid=False, automargin=True)
    return fig
