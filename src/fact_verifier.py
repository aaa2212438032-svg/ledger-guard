"""AI 确定性后置事实核查护栏（v3.4）：纯标准库正则抽取 + Decimal 白名单强制比对。

核心职责：
1. `build_fact_whitelist(audit_payload)`：从送入大模型的确定性审计 JSON 数据中，提取全部合法
   凭证号（vouchers）、原始行号（rows）与 2 位精度金额（amounts）白名单。
2. `verify_report_facts(report_markdown, whitelist)`：从大模型生成的 Markdown 正文中精准抽取
   可核查财务断言（严格避开日期、版本号、序号、百分比与笔数/天数计数），对照白名单拦截任何编造
   或篡改，返回结构化核验结果与清晰中文差异说明。
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

CENT_QUANT = Decimal("0.01")

_AMOUNT_KEYS = frozenset(
    {
        "amount",
        "total_amount",
        "upper_bound",
        "threshold",
        "q1",
        "q3",
        "iqr",
        "materiality_threshold",
        "book_total",
        "bank_total",
        "net_diff",
        "matched_amount",
        "book_only_amount",
        "bank_only_amount",
        "book_amount",
        "bank_amount",
        "diff_amount",
        "legal_total_amount",
        "dedup_risk_amount",
        "risk_amount",
        "unmatched_book_amount",
        "mismatch_diff_amount",
        "total_finding_amount",
        "compliant_amount",
    }
)

# 1. 凭证号抽取正则：标准编号形态（V002、V2026-0015、BM2026-0001 等）及显式“凭证号”语境
_VOUCHER_STD_RE = re.compile(
    r"(?<![A-Za-z0-9.])(?:V|BM|EXP|INV|D)\d{3,4}(?:-\d{2,6})?(?![A-Za-z0-9.])",
    re.IGNORECASE,
)
_VOUCHER_CTX_RE = re.compile(
    r"凭证(?:号)?\s*[:：#]?\s*([A-Za-z][A-Za-z0-9_-]{2,20})"
)

# 2. 行号抽取正则：仅匹配显式行号语境（兼容中文顿号连写，如“第 3、4 行”），绝不误抓列表序号
_ROW_CN_RE = re.compile(r"第\s*(\d+(?:\s*[、,，]\s*\d+)*)\s*行")
_ROW_LABEL_RE = re.compile(r"行号\s*[:：#]?\s*(\d+(?:\s*[、,，]\s*\d+)*)")
_ROW_EN_RE = re.compile(r"\b[Rr]ow\s*#?\s*(\d+)\b")

# 3. 金额扫描前需要遮蔽的非金额干扰模式（日期、版本号、百分比、常见计量单位）
_DATE_MASK_RE = re.compile(r"\b\d{4}[-/]\d{1,2}[-/]\d{1,2}\b")
_VERSION_MASK_RE = re.compile(r"\bv\d+(?:\.\d+)+\b", re.IGNORECASE)
_PERCENT_MASK_RE = re.compile(r"-?\d+(?:\.\d+)?\s*%")
_UNIT_MASK_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:天|日|笔|条|项|次|个|组|类|家|人|行|页|张)")

# 4. 金额抽取正则：显式货币符、元后缀、或财务关键词后的数字
_AMT_CURRENCY_RE = re.compile(r"[¥￥$]\s*(-?\d[\d,]*(?:\.\d{1,2})?)")
_AMT_YUAN_RE = re.compile(r"(?<![\d.])(-?\d[\d,]*(?:\.\d{1,2})?)\s*元")
_AMT_KEYWORD_RE = re.compile(
    r"(?:金额|总额|合计|总计|差额|阈值|上边缘|敞口|支出|报销额|实付)"
    r"\s*(?:为|达|约|约合|高达|共计|[:：=≥>=<>≤]|\s)*\s*[¥￥$]?\s*(-?\d[\d,]*(?:\.\d{1,2})?)"
)


def _parse_decimal(val: Any) -> Decimal | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, Decimal):
        return val.quantize(CENT_QUANT, rounding=ROUND_HALF_UP) if val.is_finite() else None
    text = str(val).strip().replace(",", "")
    if not text:
        return None
    try:
        dec = Decimal(text)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    return dec.quantize(CENT_QUANT, rounding=ROUND_HALF_UP)


def _collect_from_obj(
    obj: Any,
    vouchers: set[str],
    rows: set[int],
    amounts: set[Decimal],
) -> None:
    """递归遍历结构化审计数据包，提取全部合法凭证号、行号与金融金额。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "voucher_id" and v:
                vouchers.add(str(v).strip().upper())
            elif k == "voucher_ids" and isinstance(v, list):
                for item in v:
                    if item:
                        vouchers.add(str(item).strip().upper())
            elif k == "row_number" and v is not None:
                try:
                    rows.add(int(v))
                except (TypeError, ValueError):
                    pass
            elif k == "row_numbers" and isinstance(v, list):
                for item in v:
                    try:
                        rows.add(int(item))
                    except (TypeError, ValueError):
                        pass
            elif k in _AMOUNT_KEYS:
                dec = _parse_decimal(v)
                if dec is not None:
                    amounts.add(dec)
                    amounts.add(abs(dec))
            elif isinstance(v, (dict, list)):
                _collect_from_obj(v, vouchers, rows, amounts)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _collect_from_obj(item, vouchers, rows, amounts)


def build_fact_whitelist(audit_payload: dict[str, Any]) -> dict[str, Any]:
    """从提交给大模型的确定性审计数据包中提取 3 类白名单集合。"""
    vouchers: set[str] = set()
    rows: set[int] = set()
    amounts: set[Decimal] = set()

    _collect_from_obj(audit_payload, vouchers, rows, amounts)

    # 补充常见确定性衍生汇总金额（如全部门合法报销总额合计）
    dept_summary = audit_payload.get("department_summary")
    if isinstance(dept_summary, list) and dept_summary:
        dept_sum = Decimal("0.00")
        has_any = False
        for item in dept_summary:
            if isinstance(item, dict) and "total_amount" in item:
                dec = _parse_decimal(item["total_amount"])
                if dec is not None:
                    dept_sum += dec
                    has_any = True
        if has_any:
            amounts.add(dept_sum.quantize(CENT_QUANT, rounding=ROUND_HALF_UP))

    return {
        "vouchers": vouchers,
        "rows": rows,
        "amounts": amounts,
    }


def _extract_vouchers(text: str) -> list[str]:
    found: list[str] = []
    for m in _VOUCHER_STD_RE.finditer(text):
        found.append(m.group(0).strip().upper())
    for m in _VOUCHER_CTX_RE.finditer(text):
        token = m.group(1).strip().upper()
        if any(ch.isdigit() for ch in token):
            found.append(token)
    return list(dict.fromkeys(found))


def _extract_rows(text: str) -> list[int]:
    found: list[int] = []
    for pattern in (_ROW_CN_RE, _ROW_LABEL_RE):
        for m in pattern.finditer(text):
            for part in re.split(r"[、,，]", m.group(1)):
                part = part.strip()
                if part.isdigit():
                    found.append(int(part))
    for m in _ROW_EN_RE.finditer(text):
        found.append(int(m.group(1)))
    return list(dict.fromkeys(found))


def _extract_amounts(text: str) -> list[Decimal]:
    # 先遮蔽日期、版本号、百分比与非金额计数，防止误伤
    masked = _DATE_MASK_RE.sub(" ", text)
    masked = _VERSION_MASK_RE.sub(" ", masked)
    masked = _PERCENT_MASK_RE.sub(" ", masked)
    masked = _UNIT_MASK_RE.sub(" ", masked)

    found: list[Decimal] = []
    for pattern in (_AMT_CURRENCY_RE, _AMT_YUAN_RE, _AMT_KEYWORD_RE):
        for m in pattern.finditer(masked):
            dec = _parse_decimal(m.group(1))
            if dec is not None:
                found.append(dec)

    # 保序去重
    unique: list[Decimal] = []
    seen: set[Decimal] = set()
    for amt in found:
        if amt not in seen:
            seen.add(amt)
            unique.append(amt)
    return unique


def verify_report_facts(report_markdown: str, whitelist: dict[str, Any]) -> dict[str, Any]:
    """核验大模型生成的 Markdown 正文中的所有凭证号、行号与金额断言是否均存在于白名单中。"""
    text = str(report_markdown or "")
    allowed_vouchers: set[str] = set(whitelist.get("vouchers") or set())
    allowed_rows: set[int] = set(whitelist.get("rows") or set())
    allowed_amounts: set[Decimal] = set(whitelist.get("amounts") or set())

    claimed_vouchers = _extract_vouchers(text)
    claimed_rows = _extract_rows(text)
    claimed_amounts = _extract_amounts(text)

    unverified_vouchers = [v for v in claimed_vouchers if v not in allowed_vouchers]
    unverified_rows = [r for r in claimed_rows if r not in allowed_rows]
    unverified_amounts_dec = [
        a for a in claimed_amounts if (a not in allowed_amounts and abs(a) not in allowed_amounts)
    ]
    unverified_amounts = [f"{a:,.2f}" for a in unverified_amounts_dec]

    issues: list[str] = []
    for v in unverified_vouchers:
        issues.append(f"正文引用了未在账本告警中记录的凭证号：{v}")
    for r in unverified_rows:
        issues.append(f"正文引用了未在账本告警中记录的原始行号：第 {r} 行")
    for amt_s in unverified_amounts:
        issues.append(f"正文出现未在账本审计数据中记录的金额：¥{amt_s}")

    return {
        "passed": len(issues) == 0,
        "unverified_vouchers": unverified_vouchers,
        "unverified_rows": unverified_rows,
        "unverified_amounts": unverified_amounts,
        "checked_vouchers_count": len(claimed_vouchers),
        "checked_rows_count": len(claimed_rows),
        "checked_amounts_count": len(claimed_amounts),
        "issues": issues,
    }


def verify_structured_findings(
    structured_report: dict[str, Any],
    whitelist: dict[str, Any],
) -> dict[str, Any]:
    """核验结构化四大报告中所有文本槽位（管理层摘要与各 Finding 4C 字段）的事实准确性。"""
    text_parts: list[str] = [str(structured_report.get("management_summary") or "")]
    for f in structured_report.get("findings") or []:
        for key in ("title", "criteria", "cause", "effect", "recommendation"):
            val = f.get(key)
            if val:
                text_parts.append(str(val))
    combined = "\n".join(text_parts)
    return verify_report_facts(combined, whitelist)
