"""统一规则元数据与安全导出辅助（单一事实真源）。

集中维护全部审计规则的中文名称、风险等级、权重及 Excel 公式注入转义，
消除 workpaper / exporter / api 之间多份硬编码拷贝导致的漏改与漂移。
"""

from __future__ import annotations

from typing import Any

# (中文名称, 默认风险等级)
RULE_DISPLAY_META: dict[str, tuple[str, str]] = {
    "duplicate_claims": ("重复入账与报销", "高风险"),
    "keyword_red_flags": ("摘要异常关键词", "高风险"),
    "split_approvals": ("同日拆分规避审批", "中风险"),
    "split_approvals_window": ("跨日拆分规避审批", "中风险"),
    "near_threshold": ("卡线规避审批", "中风险"),
    "amount_outliers": ("大额异常波动", "中风险"),
    "timing_anomalies": ("非工作日及截止期异常", "中风险"),
}

_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def sanitize_excel_text(val: Any) -> str:
    """防御 Excel 公式注入：文本以 = + - @ \\t \\r 开头时自动加单引号安全前缀。"""
    text = str(val if val is not None else "")
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text
