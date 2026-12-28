"""异常排查规则模块（v3.2：实体归一化查重 + 滑动窗口拆单 + 对数 IQR 尖峰 + 时间/红旗词 + 多信号评分）。

全部仅使用 Python 标准库（calendar、collections、datetime、decimal、math），
金额计算全程使用 Decimal，严禁退回 float。
"""

from __future__ import annotations

import calendar
import math
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from src.normalizer import are_vendors_similar, cluster_similar_vendors, normalize_vendor_name

DEFAULT_RED_FLAG_KEYWORDS: tuple[str, ...] = (
    "无票",
    "冲销",
    "调账",
    "礼品",
    "口头批准",
    "暂估",
)


def _parse_iso_date(date_str: str) -> date | None:
    """安全解析 YYYY-MM-DD 日期字符串，格式不合法时返回 None。"""
    try:
        return date.fromisoformat(str(date_str).strip())
    except ValueError:
        return None


def detect_duplicate_claims(
    clean_records: list[dict[str, Any]],
    enable_fuzzy_vendor: bool = False,
    date_tolerance_days: int = 0,
) -> list[dict[str, Any]]:
    """规则 1：检测完全重复或实体变体重复的报销单据（默认参数 100% 向后兼容 v0.1-v2.3）。

    判定口径：
        - 默认模式（enable_fuzzy_vendor=False 且 date_tolerance_days=0）：
          以 (expense_date, vendor, amount) 精确指纹分组。
        - 高精度模式（开启实体归一化或日期容差）：
          按 (department, amount_cents) 精确分桶，桶内对日期差 <= date_tolerance_days
          且供应商相似（are_vendors_similar）的记录通过并查集归组去重。
    """
    if not enable_fuzzy_vendor and date_tolerance_days <= 0:
        groups: dict[tuple[str, str, Decimal], list[dict[str, Any]]] = defaultdict(list)

        for record in clean_records:
            key = (record["expense_date"], record["vendor"], record["amount"])
            groups[key].append(record)

        alerts: list[dict[str, Any]] = []
        for (expense_date, vendor, amount), items in groups.items():
            if len(items) >= 2:
                sorted_items = sorted(items, key=lambda r: r["row_number"])
                alerts.append(
                    {
                        "fingerprint": {
                            "expense_date": expense_date,
                            "vendor": vendor,
                            "amount": amount,
                        },
                        "count": len(sorted_items),
                        "voucher_ids": [item["voucher_id"] for item in sorted_items],
                        "row_numbers": [item["row_number"] for item in sorted_items],
                    }
                )

        alerts.sort(
            key=lambda a: (
                a["fingerprint"]["expense_date"],
                a["fingerprint"]["vendor"],
                a["fingerprint"]["amount"],
            )
        )
        return alerts

    # 高精度模式：按 (department, amount_cents) 精确分桶，避免跨金额比对
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for record in clean_records:
        amt_cents = int(record["amount"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * Decimal("100"))
        buckets[(record["department"], amt_cents)].append(record)

    alerts = []
    tol = max(0, int(date_tolerance_days))

    for (_, _), bucket_items in buckets.items():
        if len(bucket_items) < 2:
            continue

        sorted_bucket = sorted(bucket_items, key=lambda r: (r["expense_date"], r["row_number"]))
        parsed_dates = [_parse_iso_date(r["expense_date"]) for r in sorted_bucket]
        n = len(sorted_bucket)
        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(x: int, y: int) -> None:
            rx, ry = find(x), find(y)
            if rx != ry:
                parent[max(rx, ry)] = min(rx, ry)

        for i in range(n):
            di = parsed_dates[i]
            if di is None:
                continue
            vi = sorted_bucket[i]["vendor"]
            for j in range(i + 1, n):
                dj = parsed_dates[j]
                if dj is None:
                    continue
                if abs((dj - di).days) > tol:
                    # 桶内已按日期升序排列，超出容差可直接提前终止内层循环
                    break
                vj = sorted_bucket[j]["vendor"]
                matched = are_vendors_similar(vi, vj) if enable_fuzzy_vendor else (vi == vj)
                if matched:
                    union(i, j)

        comp_map: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for idx, rec in enumerate(sorted_bucket):
            comp_map[find(idx)].append(rec)

        for comp_items in comp_map.values():
            if len(comp_items) < 2:
                continue
            ordered = sorted(comp_items, key=lambda r: r["row_number"])
            unique_vendors = list(dict.fromkeys(r["vendor"] for r in ordered))
            unique_dates = sorted({r["expense_date"] for r in ordered})
            is_exact = len(unique_vendors) == 1 and len(unique_dates) == 1
            date_label = (
                unique_dates[0]
                if len(unique_dates) == 1
                else f"{unique_dates[0]} ~ {unique_dates[-1]}"
            )
            canonical_vendor = normalize_vendor_name(unique_vendors[0]) or unique_vendors[0]
            alerts.append(
                {
                    "fingerprint": {
                        "expense_date": date_label,
                        "vendor": unique_vendors[0],
                        "amount": ordered[0]["amount"],
                    },
                    "match_mode": "精确匹配" if is_exact else "实体归一化模糊匹配",
                    "canonical_vendor": canonical_vendor,
                    "vendors_involved": unique_vendors,
                    "count": len(ordered),
                    "voucher_ids": [item["voucher_id"] for item in ordered],
                    "row_numbers": [item["row_number"] for item in ordered],
                }
            )

    alerts.sort(
        key=lambda a: (
            a["fingerprint"]["expense_date"],
            a["fingerprint"]["vendor"],
            a["fingerprint"]["amount"],
        )
    )
    return alerts


def detect_split_approvals(
    clean_records: list[dict[str, Any]],
    threshold: Decimal = Decimal("5000"),
    min_count: int = 2,
    window_days: int = 1,
    enable_fuzzy_vendor: bool = False,
    min_single_ratio: Decimal = Decimal("0"),
    exclude_exact_duplicates: bool = False,
    category_thresholds: dict[str, Decimal] | None = None,
) -> list[dict[str, Any]]:
    """规则 2：检测疑似拆单绕过审批线（支持同日、跨日滑动窗口、分科目审批线、实体归一化与零星单据过滤）。

    参数:
        clean_records: 清洗后的合法记录列表
        threshold: 默认单笔审批线阈值（默认 Decimal("5000")）
        min_count: 触发拆单的最少笔数（默认 2）
        window_days: 滑动时间窗口天数（默认 1 天即“同日拆单”，保证 v0.1 100% 向后兼容）
        enable_fuzzy_vendor: 是否在同部门内先用并查集聚类供应商变体（默认 False 保持兼容）
        min_single_ratio: 参与拆单的单笔金额下限比例（相对于有效阈值，默认 0 保持兼容）
        exclude_exact_duplicates: 是否在拆单累加前剔除同日同供应商同金额的重复报销副单（默认 False）
        category_thresholds: 可选的分费用类别审批线映射（优先覆盖全局 threshold）
    """
    cat_map = {str(k).strip(): v for k, v in (category_thresholds or {}).items() if str(k).strip()}

    def _effective_threshold(rec: dict[str, Any]) -> Decimal:
        if not cat_map:
            return threshold
        cat = str(rec.get("category", "")).strip()
        return cat_map.get(cat, threshold)

    # 若开启实体归一化，按部门独立聚类供应商名称
    dept_vendor_map: dict[str, dict[str, str]] = {}
    if enable_fuzzy_vendor:
        vendors_by_dept: dict[str, list[str]] = defaultdict(list)
        for rec in clean_records:
            vendors_by_dept[rec["department"]].append(rec["vendor"])
        for dept, vlist in vendors_by_dept.items():
            dept_vendor_map[dept] = cluster_similar_vendors(vlist)

    def _group_vendor(rec: dict[str, Any]) -> str:
        if not enable_fuzzy_vendor:
            return rec["vendor"]
        return dept_vendor_map.get(rec["department"], {}).get(rec["vendor"], rec["vendor"])

    if window_days <= 1:
        groups: dict[tuple[str, str, str, Decimal], list[dict[str, Any]]] = defaultdict(list)
        for record in clean_records:
            eff_t = _effective_threshold(record)
            min_single_amount = eff_t * min_single_ratio
            if min_single_amount <= record["amount"] < eff_t:
                key = (record["expense_date"], record["department"], _group_vendor(record), eff_t)
                groups[key].append(record)

        alerts: list[dict[str, Any]] = []
        for (expense_date, department, vendor, eff_t), items in groups.items():
            working = sorted(items, key=lambda r: r["row_number"])
            if exclude_exact_duplicates:
                seen_dup: set[tuple[str, Decimal]] = set()
                dedup_items = []
                for it in working:
                    dk = (it["expense_date"], it["amount"])
                    if dk in seen_dup:
                        continue
                    seen_dup.add(dk)
                    dedup_items.append(it)
                working = dedup_items

            if len(working) < min_count:
                continue
            total_amount = sum((item["amount"] for item in working), start=Decimal("0"))
            if total_amount >= eff_t:
                alerts.append(
                    {
                        "group": {
                            "expense_date": expense_date,
                            "department": department,
                            "vendor": vendor,
                        },
                        "count": len(working),
                        "total_amount": total_amount,
                        "threshold": eff_t,
                        "voucher_ids": [item["voucher_id"] for item in working],
                        "row_numbers": [item["row_number"] for item in working],
                    }
                )

        alerts.sort(
            key=lambda a: (
                a["group"]["expense_date"],
                a["group"]["department"],
                a["group"]["vendor"],
            )
        )
        return alerts

    # 跨日滑动时间窗口模式（window_days > 1）
    dept_vendor_groups: dict[tuple[str, str, Decimal], list[tuple[date, dict[str, Any]]]] = defaultdict(list)
    for record in clean_records:
        eff_t = _effective_threshold(record)
        min_single_amount = eff_t * min_single_ratio
        if not (min_single_amount <= record["amount"] < eff_t):
            continue
        parsed_date = _parse_iso_date(record["expense_date"])
        if parsed_date is None:
            continue
        key = (record["department"], _group_vendor(record), eff_t)
        dept_vendor_groups[key].append((parsed_date, record))

    max_span = timedelta(days=window_days)
    alerts = []

    for (department, vendor, eff_t), dated_items in dept_vendor_groups.items():
        dated_items.sort(key=lambda pair: (pair[0], pair[1]["row_number"]))

        if exclude_exact_duplicates:
            seen_dup_win: set[tuple[str, Decimal]] = set()
            filtered_dated: list[tuple[date, dict[str, Any]]] = []
            for dt_obj, rec in dated_items:
                dk = (rec["expense_date"], rec["amount"])
                if dk in seen_dup_win:
                    continue
                seen_dup_win.add(dk)
                filtered_dated.append((dt_obj, rec))
            dated_items = filtered_dated

        if len(dated_items) < min_count:
            continue

        # 收集所有满足条件的极大滑动窗口
        candidates: list[tuple[frozenset[tuple[int, str]], list[tuple[date, dict[str, Any]]]]] = []
        n = len(dated_items)
        right = 0
        for left in range(n):
            start_dt = dated_items[left][0]
            if right < left:
                right = left
            while right + 1 < n and (dated_items[right + 1][0] - start_dt) < max_span:
                right += 1

            window_slice = dated_items[left : right + 1]
            if len(window_slice) < min_count:
                continue
            total_amount = sum((rec["amount"] for _, rec in window_slice), start=Decimal("0"))
            if total_amount >= eff_t:
                sig = frozenset((rec["row_number"], rec["voucher_id"]) for _, rec in window_slice)
                candidates.append((sig, window_slice))

        # 去重：移除与其他候选完全相同或被严格包含的子窗口，防止连续多笔重复刷屏
        deduped: list[tuple[frozenset[tuple[int, str]], list[tuple[date, dict[str, Any]]]]] = []
        for idx, (sig, window_slice) in enumerate(candidates):
            is_dominated = False
            for other_idx, (other_sig, _) in enumerate(candidates):
                if other_idx == idx:
                    continue
                if sig < other_sig or (sig == other_sig and other_idx < idx):
                    is_dominated = True
                    break
            if not is_dominated:
                deduped.append((sig, window_slice))

        for _, window_slice in deduped:
            sorted_items = sorted((rec for _, rec in window_slice), key=lambda r: r["row_number"])
            start_str = window_slice[0][0].isoformat()
            end_str = window_slice[-1][0].isoformat()
            date_label = start_str if start_str == end_str else f"{start_str} ~ {end_str}"
            total_amount = sum((item["amount"] for item in sorted_items), start=Decimal("0"))
            raw_vendors = list(dict.fromkeys(item["vendor"] for item in sorted_items))
            alerts.append(
                {
                    "group": {
                        "expense_date": date_label,
                        "start_date": start_str,
                        "end_date": end_str,
                        "window_days": window_days,
                        "department": department,
                        "vendor": vendor,
                        "vendors_involved": raw_vendors,
                    },
                    "count": len(sorted_items),
                    "total_amount": total_amount,
                    "threshold": eff_t,
                    "voucher_ids": [item["voucher_id"] for item in sorted_items],
                    "row_numbers": [item["row_number"] for item in sorted_items],
                }
            )

    alerts.sort(
        key=lambda a: (
            a["group"].get("start_date", a["group"]["expense_date"]),
            a["group"]["department"],
            a["group"]["vendor"],
        )
    )
    return alerts


def _decimal_percentile_linear(sorted_values: list[Decimal], p: Decimal) -> Decimal:
    """使用纯 Decimal 线性插值计算分位数（与 Excel PERCENTILE.INC 口径一致）。"""
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]

    pos = Decimal(n - 1) * p
    lower_idx = int(pos)
    upper_idx = lower_idx + 1 if lower_idx + 1 < n else lower_idx
    fraction = pos - Decimal(lower_idx)
    return sorted_values[lower_idx] + (sorted_values[upper_idx] - sorted_values[lower_idx]) * fraction


def _float_percentile_linear(sorted_values: list[float], p: float) -> float:
    n = len(sorted_values)
    if n == 1:
        return sorted_values[0]
    pos = (n - 1) * p
    lo = int(pos)
    hi = lo + 1 if lo + 1 < n else lo
    frac = pos - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def detect_amount_outliers(
    clean_records: list[dict[str, Any]],
    iqr_multiplier: Decimal = Decimal("1.5"),
    min_group_size: int = 4,
    materiality_threshold: Decimal = Decimal("0"),
    method: str = "iqr",
) -> list[dict[str, Any]]:
    """规则 3：按费用类别检测大额异常尖峰（支持普通 IQR 与右偏稳健对数 log_iqr）。

    判定口径：
        1. 按 category（费用类别）分组，组内记录数 < min_group_size 时跳过；
        2. method == "iqr"：在原始金额空间计算 Q1、Q3、IQR 与 upper_bound = Q3 + k * IQR；
        3. method == "log_iqr"：在对数空间 ln(1 + amount) 计算分位数与上边缘，再通过 expm1 还原回金额阈值，
           专门适配企业费用数据的右偏长尾分布，大幅压低正常大额单据误报；
        4. 仅当 amount > upper_bound 且 amount >= materiality_threshold 时产出告警。
    """
    if method not in ("iqr", "log_iqr"):
        raise ValueError(f"不支持的异常检测方法：{method}，仅允许 'iqr' 或 'log_iqr'")

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in clean_records:
        groups[record["category"]].append(record)

    alerts: list[dict[str, Any]] = []
    for category, items in groups.items():
        if len(items) < min_group_size:
            continue

        sorted_amounts = sorted(item["amount"] for item in items)
        q1 = _decimal_percentile_linear(sorted_amounts, Decimal("0.25"))
        q3 = _decimal_percentile_linear(sorted_amounts, Decimal("0.75"))
        iqr = q3 - q1

        if method == "log_iqr":
            log_vals = sorted(math.log1p(float(a)) for a in sorted_amounts if a > 0)
            if len(log_vals) < min_group_size:
                continue
            lq1 = _float_percentile_linear(log_vals, 0.25)
            lq3 = _float_percentile_linear(log_vals, 0.75)
            liqr = lq3 - lq1
            upper_log = lq3 + float(iqr_multiplier) * liqr
            upper_bound = Decimal(str(round(math.expm1(upper_log), 2))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        else:
            upper_bound = q3 + iqr_multiplier * iqr

        for item in items:
            if item["amount"] > upper_bound and item["amount"] >= materiality_threshold:
                alerts.append(
                    {
                        "category": category,
                        "voucher_id": item["voucher_id"],
                        "row_number": item["row_number"],
                        "expense_date": item["expense_date"],
                        "department": item["department"],
                        "vendor": item["vendor"],
                        "amount": item["amount"],
                        "q1": q1,
                        "q3": q3,
                        "iqr": iqr,
                        "upper_bound": upper_bound,
                        "materiality_threshold": materiality_threshold,
                        "method": method,
                    }
                )

    alerts.sort(key=lambda a: (a["category"], -a["amount"], a["row_number"]))
    return alerts


_TRAVEL_CATEGORY_KEYWORDS: tuple[str, ...] = ("差旅", "住宿", "交通", "机票", "酒店")


def pair_and_net_reversals(
    positive_records: list[dict[str, Any]],
    reversal_records: list[dict[str, Any]],
    enable_fuzzy_vendor: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """红字冲销凭证 1 对 1 自动配对对冲（纯函数，Decimal 精确核算）。

    配对逻辑：
        按 (department, abs(amount_cents)) 分组，在同往来单位（支持实体归一化）条件下，
        优先配对日期不晚于冲销日且间隔最小的正数凭证；若均晚于冲销日则选同组日期最近者。
    返回:
        (active_positive_records, paired_reversals, unmatched_reversals)
    """
    if not reversal_records:
        return list(positive_records), [], []

    def _cents(rec: dict[str, Any]) -> int:
        amt = abs(rec["amount"])
        return int(amt.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) * Decimal("100"))

    pos_used: set[int] = set()
    paired: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []

    pos_by_bucket: dict[tuple[str, int], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for idx, rec in enumerate(positive_records):
        pos_by_bucket[(rec["department"], _cents(rec))].append((idx, rec))

    for rev in sorted(reversal_records, key=lambda r: (r["expense_date"], r["row_number"])):
        bucket = pos_by_bucket.get((rev["department"], _cents(rev)), [])
        rev_dt = _parse_iso_date(rev["expense_date"])
        rev_vendor = rev["vendor"]

        candidates: list[tuple[int, int, int, dict[str, Any]]] = []
        for p_idx, pos in bucket:
            if p_idx in pos_used:
                continue
            pos_vendor = pos["vendor"]
            vendor_ok = (
                are_vendors_similar(pos_vendor, rev_vendor)
                if enable_fuzzy_vendor
                else (pos_vendor.strip().lower() == rev_vendor.strip().lower())
            )
            if not vendor_ok:
                continue

            pos_dt = _parse_iso_date(pos["expense_date"])
            if rev_dt is not None and pos_dt is not None:
                diff = (rev_dt - pos_dt).days
                # 优先不晚于冲销日（priority=0），其次按距离绝对值升序
                priority = 0 if diff >= 0 else 1
                dist = abs(diff)
            else:
                priority = 2
                dist = 0
            candidates.append((priority, dist, p_idx, pos))

        if candidates:
            candidates.sort(key=lambda t: (t[0], t[1], t[3]["row_number"]))
            _, _, best_idx, best_pos = candidates[0]
            pos_used.add(best_idx)
            paired.append(
                {
                    "original_voucher_id": best_pos["voucher_id"],
                    "original_row_number": int(best_pos["row_number"]),
                    "original_date": best_pos["expense_date"],
                    "reversal_voucher_id": rev["voucher_id"],
                    "reversal_row_number": int(rev["row_number"]),
                    "reversal_date": rev["expense_date"],
                    "department": rev["department"],
                    "vendor": rev["vendor"],
                    "amount": abs(rev["amount"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                }
            )
        else:
            unmatched.append(
                {
                    "voucher_id": rev["voucher_id"],
                    "row_number": int(rev["row_number"]),
                    "expense_date": rev["expense_date"],
                    "department": rev["department"],
                    "vendor": rev["vendor"],
                    "amount": rev["amount"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                    "note": str(rev.get("note", "")),
                }
            )

    active_positives = [rec for idx, rec in enumerate(positive_records) if idx not in pos_used]
    return active_positives, paired, unmatched


def detect_timing_anomalies(
    clean_records: list[dict[str, Any]],
    period_end_days: int = 3,
    period_end_min_amount: Decimal = Decimal("2000"),
    materiality_threshold: Decimal = Decimal("0"),
    exempt_travel_weekend: bool = False,
) -> list[dict[str, Any]]:
    """规则 4：时间维度异常检测（非工作日入账 + 月末突击大额报销）。

    判定口径（单笔金额均需 >= materiality_threshold）：
        1. 非工作日入账：周六（5）或周日（6）；当 exempt_travel_weekend=True 时，
           豁免类别包含 差旅/住宿/交通/机票/酒店 的记录（不影响月末大额检测）；
        2. 期末突击大额：落在当月最后 period_end_days 天内（通过 calendar.monthrange 精确计算大小月与闰年）
           且金额 >= period_end_min_amount。
    """
    weekday_names = {5: "周六", 6: "周日"}
    alerts: list[dict[str, Any]] = []

    for record in clean_records:
        amount = record["amount"]
        if amount < materiality_threshold:
            continue

        parsed_date = _parse_iso_date(record["expense_date"])
        if parsed_date is None:
            continue

        category_text = str(record.get("category", ""))
        is_travel_exempt = exempt_travel_weekend and any(
            kw in category_text for kw in _TRAVEL_CATEGORY_KEYWORDS
        )

        reasons: list[str] = []
        is_weekend = parsed_date.weekday() >= 5 and not is_travel_exempt
        if is_weekend:
            reasons.append(f"非工作日入账（{weekday_names[parsed_date.weekday()]}）")

        last_day = calendar.monthrange(parsed_date.year, parsed_date.month)[1]
        days_to_end = last_day - parsed_date.day
        is_period_end = (
            period_end_days > 0
            and days_to_end < period_end_days
            and amount >= period_end_min_amount
        )
        if is_period_end:
            reasons.append(f"月末最后 {period_end_days} 天大额报销（>= {period_end_min_amount:.2f}）")

        if reasons:
            alerts.append(
                {
                    "voucher_id": record["voucher_id"],
                    "row_number": record["row_number"],
                    "expense_date": record["expense_date"],
                    "department": record["department"],
                    "category": record["category"],
                    "vendor": record["vendor"],
                    "amount": amount,
                    "is_weekend": is_weekend,
                    "is_period_end": is_period_end,
                    "reasons": reasons,
                }
            )

    alerts.sort(key=lambda a: (a["expense_date"], a["row_number"]))
    return alerts


def detect_keyword_red_flags(
    clean_records: list[dict[str, Any]],
    keywords: tuple[str, ...] = DEFAULT_RED_FLAG_KEYWORDS,
    custom_keywords: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """规则 5：摘要/备注异常关键词检测（支持合并内置关键词与企业自定义敏感词库）。"""
    alerts: list[dict[str, Any]] = []
    builtin_list = [kw for kw in keywords if kw]
    custom_map: dict[str, dict[str, Any]] = {}
    for item in custom_keywords or []:
        kw = str(item.get("keyword") or "").strip()
        if kw:
            custom_map[kw] = {
                "keyword": kw,
                "risk_level": str(item.get("risk_level") or "中风险"),
                "note": str(item.get("note") or ""),
            }
    all_keywords = list(dict.fromkeys([*builtin_list, *custom_map.keys()]))

    for record in clean_records:
        note = str(record.get("note", ""))
        matched = [kw for kw in all_keywords if kw in note]
        if matched:
            matched_custom = [kw for kw in matched if kw in custom_map]
            has_high = any(
                (kw in builtin_list) or (custom_map.get(kw, {}).get("risk_level") == "高风险")
                for kw in matched
            )
            alerts.append(
                {
                    "voucher_id": record["voucher_id"],
                    "row_number": record["row_number"],
                    "expense_date": record["expense_date"],
                    "department": record["department"],
                    "category": record["category"],
                    "vendor": record["vendor"],
                    "amount": record["amount"],
                    "note": note,
                    "matched_keywords": matched,
                    "matched_custom_keywords": matched_custom,
                    "risk_level": "高风险" if has_high else "中风险",
                }
            )

    alerts.sort(key=lambda a: (a["expense_date"], a["row_number"]))
    return alerts


def filter_whitelisted_records(
    records: list[dict[str, Any]],
    whitelisted_normalized_vendors: set[str],
) -> tuple[list[dict[str, Any]], int]:
    """按规范化往来单位名过滤长期白名单记录（仅豁免规则排查，不删减明细账与审计总体金额）。"""
    if not whitelisted_normalized_vendors:
        return list(records), 0
    kept: list[dict[str, Any]] = []
    exempt_count = 0
    for rec in records:
        raw_v = str(rec.get("vendor") or "").strip()
        norm_v = (normalize_vendor_name(raw_v) or raw_v).lower()
        if norm_v and (norm_v in whitelisted_normalized_vendors or raw_v.lower() in whitelisted_normalized_vendors):
            exempt_count += 1
        else:
            kept.append(rec)
    return kept, exempt_count


def detect_near_threshold_approvals(
    clean_records: list[dict[str, Any]],
    default_threshold: Decimal = Decimal("5000"),
    category_thresholds: dict[str, Decimal] | None = None,
    lower_ratio: Decimal = Decimal("0.90"),
    min_count: int = 2,
    enable_fuzzy_vendor: bool = False,
) -> list[dict[str, Any]]:
    """规则 6：卡线规避审批检测（纯 Decimal 精确区间 [0.90*T, T) + 频次防误报门槛）。

    判定逻辑：
        1. 每条流水优先匹配 category_thresholds[category]，未配置则回退 default_threshold；
        2. 精确计算区间 [lower_ratio * T, T)，筛选落入紧贴审批线下方区间的单据；
        3. 按 (department, normalized_vendor) 分组统计频次（无往来单位时退化为 department）；
        4. 单笔偶发落在该区间不触发告警；同组命中 >= min_count（默认 2 笔）标为“中风险”，
           命中 >= 3 笔标为“高风险”。
    """
    cat_map = {str(k).strip(): v for k, v in (category_thresholds or {}).items() if str(k).strip()}
    min_hits = max(2, int(min_count))

    dept_vendor_map: dict[str, dict[str, str]] = {}
    if enable_fuzzy_vendor:
        vendors_by_dept: dict[str, list[str]] = defaultdict(list)
        for rec in clean_records:
            vendors_by_dept[str(rec.get("department") or "")].append(str(rec.get("vendor") or ""))
        for dept, vlist in vendors_by_dept.items():
            dept_vendor_map[dept] = cluster_similar_vendors(vlist)

    groups: dict[tuple[str, str, Decimal], list[dict[str, Any]]] = defaultdict(list)
    for rec in clean_records:
        cat = str(rec.get("category") or "").strip()
        eff_t = cat_map.get(cat, default_threshold)
        if eff_t <= 0:
            continue
        lower_bound = (eff_t * lower_ratio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        amt = rec["amount"]
        if lower_bound <= amt < eff_t:
            dept = str(rec.get("department") or "").strip()
            raw_v = str(rec.get("vendor") or "").strip()
            if not raw_v:
                norm_v = ""
            elif enable_fuzzy_vendor:
                norm_v = dept_vendor_map.get(dept, {}).get(raw_v, normalize_vendor_name(raw_v) or raw_v)
            else:
                norm_v = normalize_vendor_name(raw_v) or raw_v
            groups[(dept, norm_v, eff_t)].append(rec)

    alerts: list[dict[str, Any]] = []
    pct_low = int((lower_ratio * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    for (dept, norm_v, eff_t), items in groups.items():
        if len(items) < min_hits:
            continue
        ordered = sorted(items, key=lambda r: (r["expense_date"], r["row_number"]))
        lower_bound = (eff_t * lower_ratio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total_amount = sum((it["amount"] for it in ordered), start=Decimal("0")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        raw_vendors = list(dict.fromkeys(str(it.get("vendor") or "") for it in ordered if it.get("vendor")))
        categories_hit = list(dict.fromkeys(str(it.get("category") or "") for it in ordered if it.get("category")))
        risk_level = "高风险" if len(ordered) >= 3 else "中风险"
        alerts.append(
            {
                "department": dept,
                "vendor": raw_vendors[0] if raw_vendors else "",
                "canonical_vendor": norm_v,
                "vendors_involved": raw_vendors,
                "categories": categories_hit,
                "threshold": eff_t,
                "lower_bound": lower_bound,
                "ratio_band": f"{pct_low}%–100%",
                "count": len(ordered),
                "total_amount": total_amount,
                "risk_level": risk_level,
                "voucher_ids": [it["voucher_id"] for it in ordered],
                "row_numbers": [it["row_number"] for it in ordered],
            }
        )

    alerts.sort(key=lambda a: (-a["count"], a["department"], a["canonical_vendor"]))
    return alerts


_RULE_BASE_WEIGHTS: dict[str, int] = {
    "duplicate_claims": 45,
    "keyword_red_flags": 40,
    "split_approvals": 35,
    "split_approvals_window": 35,
    "near_threshold": 30,
    "amount_outliers": 30,
    "timing_anomalies": 20,
}


def compute_voucher_risk_scores(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """凭证级多信号综合风险评分（v3.2）：聚合同一凭证命中的多条规则并叠加协同加权。

    支持直接传入已落库告警格式（含 rule_name + details）或带 rule_name 的扁平告警字典。
    返回按 risk_score 降序排列的列表，每项包含：
        voucher_id, risk_score (0-100), risk_level (CRITICAL/HIGH/MEDIUM), rules_hit, rule_count
    """
    rules_by_voucher: dict[str, list[str]] = defaultdict(list)

    for alert in alerts:
        rule_name = str(alert.get("rule_name") or "unknown")
        details = alert.get("details") if isinstance(alert.get("details"), dict) else alert

        vouchers: list[str] = []
        if isinstance(details.get("voucher_ids"), list):
            vouchers.extend(str(v) for v in details["voucher_ids"] if v)
        elif details.get("voucher_id"):
            vouchers.append(str(details["voucher_id"]))

        for vid in vouchers:
            if rule_name not in rules_by_voucher[vid]:
                rules_by_voucher[vid].append(rule_name)

    scored: list[dict[str, Any]] = []
    for vid, hit_rules in rules_by_voucher.items():
        base_score = sum(_RULE_BASE_WEIGHTS.get(r, 20) for r in hit_rules)
        synergy_bonus = 15 * (len(hit_rules) - 1) if len(hit_rules) >= 2 else 0
        final_score = min(100, base_score + synergy_bonus)

        if final_score >= 75:
            level = "CRITICAL"
        elif final_score >= 45:
            level = "HIGH"
        else:
            level = "MEDIUM"

        scored.append(
            {
                "voucher_id": vid,
                "risk_score": final_score,
                "risk_level": level,
                "rules_hit": hit_rules,
                "rule_count": len(hit_rules),
            }
        )

    scored.sort(key=lambda item: (-item["risk_score"], item["voucher_id"]))
    return scored
