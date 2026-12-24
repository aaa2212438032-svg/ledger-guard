"""Plotly 定制暗黑金融图表层（v0.5）。"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

import plotly.graph_objects as go

from frontend.styles import get_rule_meta, get_severity_color

CYAN_PALETTE = ["#38BDF8", "#0EA5E9", "#0284C7", "#22D3EE", "#67E8F9", "#06B6D4"]


def _apply_dark_layout(fig: go.Figure, title: str, height: int = 340) -> go.Figure:
    fig.update_layout(
        title={
            "text": title,
            "font": {"size": 15, "color": "#F8FAFC", "family": "sans-serif"},
            "x": 0.02,
            "y": 0.95,
        },
        height=height,
        margin={"l": 16, "r": 24, "t": 54, "b": 28},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"color": "#E2E8F0", "size": 12},
        xaxis={
            "gridcolor": "rgba(148,163,184,0.12)",
            "zerolinecolor": "rgba(148,163,184,0.2)",
            "tickfont": {"color": "#CBD5E1"},
        },
        yaxis={
            "gridcolor": "rgba(148,163,184,0.12)",
            "zerolinecolor": "rgba(148,163,184,0.2)",
            "tickfont": {"color": "#CBD5E1"},
        },
        hoverlabel={
            "bgcolor": "#0F172A",
            "bordercolor": "#38BDF8",
            "font": {"color": "#F8FAFC", "size": 12},
        },
        showlegend=False,
    )
    return fig


def build_department_bar_chart(departments: list[dict[str, Any]]) -> go.Figure:
    """左栏竖向柱状图：展示各部门报销总金额（青蓝色系、柱顶标额、精准 hover）。"""
    fig = go.Figure()
    if not departments:
        _apply_dark_layout(fig, "各部门报销总金额（元）")
        fig.add_annotation(
            text="暂无部门费用数据",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": "#94A3B8", "size": 13},
        )
        return fig

    names = [str(item.get("department", "未知部门")) for item in departments]
    amounts_exact = [str(item.get("total_amount", "0.00")) for item in departments]
    # Plotly 仅在像素坐标渲染中使用数值高度；展示文本严格使用后端精确字符串
    amounts_num = [float(Decimal(val)) for val in amounts_exact]
    counts = [int(item.get("expense_count", 0)) for item in departments]
    colors = [CYAN_PALETTE[idx % len(CYAN_PALETTE)] for idx in range(len(names))]
    text_labels = [f"¥{val}" for val in amounts_exact]
    customdata = list(zip(amounts_exact, counts))

    fig.add_trace(
        go.Bar(
            x=names,
            y=amounts_num,
            text=text_labels,
            textposition="outside",
            textfont={"color": "#E2E8F0", "size": 11},
            marker={"color": colors, "line": {"color": "rgba(186,230,253,0.45)", "width": 1}},
            customdata=customdata,
            hovertemplate=(
                "<b>%{x}</b><br>"
                "总金额：¥%{customdata[0]}<br>"
                "报销笔数：%{customdata[1]} 笔"
                "<extra></extra>"
            ),
        )
    )
    _apply_dark_layout(fig, "各部门报销总金额（元）")
    fig.update_yaxes(title_text="", tickprefix="¥", automargin=True)
    fig.update_xaxes(title_text="", automargin=True)
    # 留出柱顶标签呼吸空间
    max_val = max(amounts_num) if amounts_num else 0.0
    if max_val > 0:
        fig.update_yaxes(range=[0, max_val * 1.18])
    return fig


def build_alert_rule_bar_chart(alerts: list[dict[str, Any]]) -> go.Figure:
    """右栏横向条形图：按规则统计命中告警数量（高危红 / 中危琥珀）。"""
    fig = go.Figure()
    if not alerts:
        _apply_dark_layout(fig, "风险规则命中分布")
        fig.add_annotation(
            text="当前批次 0 告警，账本安全",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": "#6EE7B7", "size": 13},
        )
        return fig

    counter = Counter(str(item.get("rule_name", "unknown")) for item in alerts)
    # 升序排列让横向条形图最高项位于最上方
    sorted_items = sorted(counter.items(), key=lambda pair: (pair[1], pair[0]))

    labels: list[str] = []
    values: list[int] = []
    colors: list[str] = []
    for rule_name, count in sorted_items:
        cn_label, severity = get_rule_meta(rule_name)
        labels.append(cn_label)
        values.append(count)
        colors.append(get_severity_color(severity))

    fig.add_trace(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            text=[f"{v} 项" for v in values],
            textposition="outside",
            textfont={"color": "#E2E8F0", "size": 12},
            marker={"color": colors, "line": {"color": "rgba(255,255,255,0.22)", "width": 1}},
            hovertemplate="<b>%{y}</b><br>命中数量：%{x} 项<extra></extra>",
        )
    )
    _apply_dark_layout(fig, "风险规则命中分布")
    fig.update_xaxes(title_text="", dtick=1, automargin=True)
    fig.update_yaxes(title_text="", automargin=True)
    max_val = max(values) if values else 0
    if max_val > 0:
        fig.update_xaxes(range=[0, max_val * 1.28])
    return fig
