"""Plotly 真实业务图表层（严格遵循统一语义配色，严禁虚构维度或对离散类别画折线）。

配色规范：
- 正常 / 未见异常金额：钴蓝 `#1A56FF`
- 高风险涉险：警示玫红 `#E11D48`
- 中风险规则：琥珀黄 `#D97706`
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any

import plotly.graph_objects as go

from frontend.styles import get_rule_meta, get_severity_color

COBALT = "#1A56FF"
ROSE = "#E11D48"
AMBER = "#D97706"
INK = "#0F172A"
MUTED = "#64748B"
SOFT_GRID = "#F1F5F9"


def _apply_clean_layout(fig: go.Figure, height: int = 240) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 10, "r": 16, "t": 18, "b": 28},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        font={"color": "#334155", "size": 11, "family": "Inter, PingFang SC, Microsoft YaHei, sans-serif"},
        xaxis={
            "showgrid": False,
            "linecolor": "#E2E8F0",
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


def build_daily_trend_chart(daily_trend: list[dict[str, Any]]) -> go.Figure:
    """左栏：真实时间轴「按日期报销与涉险金额走势图」（杜绝对离散部门画折线）。"""
    fig = go.Figure()
    if not daily_trend:
        _apply_clean_layout(fig, height=270)
        fig.add_annotation(
            text="暂无按日流水走势数据",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": MUTED, "size": 12},
        )
        return fig

    dates = [str(item["date"]) for item in daily_trend]
    totals_str = [f"{Decimal(str(item['total_amount'])):.2f}" for item in daily_trend]
    risks_str = [f"{Decimal(str(item['risk_amount'])):.2f}" for item in daily_trend]
    totals_num = [float(Decimal(v)) for v in totals_str]
    risks_num = [float(Decimal(v)) for v in risks_str]

    fig.add_trace(
        go.Scatter(
            x=dates,
            y=totals_num,
            mode="lines",
            line={"color": COBALT, "width": 2},
            fill="tozeroy",
            fillcolor="rgba(26, 86, 255, 0.07)",
            customdata=list(zip(totals_str, risks_str)),
            hovertemplate=(
                "<b>%{x}</b><br>"
                "当日总额：¥%{customdata[0]}<br>"
                "当日例外金额：¥%{customdata[1]}"
                "<extra></extra>"
            ),
            name="当日总额",
        )
    )

    # 仅在涉险金额 > 0 的日期叠加警示玫红峰值散点，突出风险高点
    risk_dates = [d for d, r in zip(dates, risks_num) if r > 0]
    risk_vals = [r for r in risks_num if r > 0]
    risk_labels = [s for s, r in zip(risks_str, risks_num) if r > 0]
    if risk_dates:
        fig.add_trace(
            go.Scatter(
                x=risk_dates,
                y=risk_vals,
                mode="markers",
                marker={"color": ROSE, "size": 7, "line": {"color": "#FFFFFF", "width": 1.2}},
                customdata=risk_labels,
                hovertemplate="<b>%{x}</b><br>例外金额：¥%{customdata}<extra></extra>",
                name="异常时点",
            )
        )

    _apply_clean_layout(fig, height=240)
    fig.update_layout(margin={"l": 10, "r": 26, "t": 18, "b": 28})
    fig.update_yaxes(tickprefix="¥", automargin=True)
    fig.update_xaxes(nticks=5, automargin=True)
    return fig


def build_department_bar_chart(departments: list[dict[str, Any]]) -> go.Figure:
    """中栏：「各部门未见异常金额与例外事项金额对比堆叠柱状图」（100% 真实去重数据 + 均值虚线）。"""
    fig = go.Figure()
    if not departments:
        _apply_clean_layout(fig, height=270)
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
    totals_dec = [Decimal(str(item.get("total_amount", "0.00"))) for item in departments]
    risks_dec = [Decimal(str(item.get("risk_amount", "0.00"))) for item in departments]
    compliant_dec = [
        Decimal(str(item["compliant_amount"]))
        if "compliant_amount" in item
        else max(Decimal("0.00"), t - r)
        for item, t, r in zip(departments, totals_dec, risks_dec)
    ]

    totals_num = [float(v) for v in totals_dec]
    compliant_num = [float(v) for v in compliant_dec]
    risks_num = [float(v) for v in risks_dec]
    counts = [int(item.get("expense_count", 0)) for item in departments]
    customdata = [
        (f"{t:.2f}", f"{c:.2f}", f"{r:.2f}", cnt)
        for t, c, r, cnt in zip(totals_dec, compliant_dec, risks_dec, counts)
    ]

    fig.add_trace(
        go.Bar(
            x=names,
            y=compliant_num,
            marker={"color": COBALT},
            width=0.52,
            customdata=customdata,
            hovertemplate=(
                "<b>%{x}</b><br>"
                "总体金额：¥%{customdata[0]}（%{customdata[3]} 笔）<br>"
                "未见异常：¥%{customdata[1]}<br>"
                "例外事项：¥%{customdata[2]}"
                "<extra></extra>"
            ),
            name="未见异常",
        )
    )
    fig.add_trace(
        go.Bar(
            x=names,
            y=risks_num,
            marker={"color": ROSE},
            width=0.52,
            customdata=customdata,
            hovertemplate=(
                "<b>%{x}</b><br>"
                "总体金额：¥%{customdata[0]}（%{customdata[3]} 笔）<br>"
                "未见异常：¥%{customdata[1]}<br>"
                "例外事项：¥%{customdata[2]}"
                "<extra></extra>"
            ),
            name="例外事项",
        )
    )

    avg_val = sum(totals_num) / len(totals_num) if totals_num else 0.0
    if avg_val > 0:
        fig.add_hline(
            y=avg_val,
            line_dash="dot",
            line_color="#475569",
            line_width=1.3,
        )
        fig.add_annotation(
            x=1.0,
            xref="paper",
            y=avg_val,
            yref="y",
            yshift=11,
            xanchor="right",
            text="部门均值",
            showarrow=False,
            bgcolor="rgba(255,255,255,0.88)",
            font={"color": "#475569", "size": 10},
        )

    _apply_clean_layout(fig, height=240)
    fig.update_layout(barmode="stack")
    fig.update_yaxes(tickprefix="¥", automargin=True)
    fig.update_xaxes(automargin=True)
    return fig


def build_alert_rule_bar_chart(alerts: list[dict[str, Any]]) -> go.Figure:
    """右栏：「审计程序例外事项分布」横向条形图（按风险等级与数量排序，高风险玫红/中风险琥珀）。"""
    fig = go.Figure()
    if not alerts:
        _apply_clean_layout(fig, height=270)
        fig.add_annotation(
            text="当前参数下未见审计疑点",
            xref="paper",
            yref="paper",
            x=0.5,
            y=0.5,
            showarrow=False,
            font={"color": "#059669", "size": 12},
        )
        return fig

    counter = Counter(str(item.get("rule_name", "unknown")) for item in alerts)
    # 升序排列让高风险且数量最多的规则显示在最上方
    sev_priority = {"high": 1, "medium": 0}
    sorted_items = sorted(
        counter.items(),
        key=lambda pair: (sev_priority.get(get_rule_meta(pair[0])[1], 0), pair[1], pair[0]),
    )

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
            cliponaxis=False,
            textfont={"color": INK, "size": 11},
            marker={"color": colors},
            width=0.46,
            hovertemplate="<b>%{y}</b><br>命中：%{x} 项<extra></extra>",
        )
    )
    _apply_clean_layout(fig, height=240)
    fig.update_layout(margin={"l": 10, "r": 36, "t": 18, "b": 28})
    fig.update_xaxes(dtick=1, automargin=True)
    fig.update_yaxes(automargin=True)
    max_val = max(values) if values else 0
    if max_val > 0:
        fig.update_xaxes(range=[0, max_val * 1.45])
    return fig
