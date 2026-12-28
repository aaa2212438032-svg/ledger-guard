"""四大（PwC / KPMG）标准内部审计报告确定性骨架与量化评级模块（v3.6）。

核心理念：
- 由 Python + Decimal 确定性构建报告骨架、PwC 风格积分、事实证据表、积极观察与管理层行动计划；
- 大模型仅负责输出受控 JSON 短句填入各 Finding 的专业定性槽位（标题/标准/成因/影响/建议），
  彻底消除“大模型自由写作文”导致的 AI 味、数字漂移与格式错乱。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

CENT_QUANT = Decimal("0.01")

# PwC 风格分级与积分：每项归并后的控制缺陷 Finding 只计 1 次分，严禁按告警条数虚高叠加
RATING_SCORES: dict[str, int] = {
    "Critical": 40,  # 预留，不自动直标
    "High": 10,
    "Medium": 3,
    "Low": 1,
}

# 规则归类配置：(category_key, default_title, rating, control_area, default_owner, default_due, default_criteria, default_cause, default_effect, default_recommendation)
_RULE_CATEGORY_MAP: dict[str, str] = {
    "duplicate_claims": "duplicate_claims",
    "keyword_red_flags": "keyword_red_flags",
    "split_approvals": "split_approvals",
    "split_approvals_window": "split_approvals",  # 同日/跨日拆单合并为同一类控制缺陷
    "near_threshold": "near_threshold",
    "amount_outliers": "amount_outliers",
    "timing_anomalies": "timing_anomalies",
}

_CATEGORY_SPECS: dict[str, dict[str, str]] = {
    "duplicate_claims": {
        "default_title": "疑似重复报销未有效拦截",
        "rating": "High",
        "control_area": "票据审核与入账控制",
        "default_owner": "财务核算主管",
        "default_due": "2 个工作日内",
        "criteria": "《企业费用报销与票据管理制度》要求每笔原始凭证仅允许报销一次，严禁重复列支与重复付款。",
        "cause": "费用入账环节缺乏供应商实体归一化与日期容差自动查重校验，复核岗位依赖人工肉眼比对。",
        "effect": "可能导致公司资金重复流出与费用虚增，存在直接财务损失及税务合规风险。",
        "recommendation": "立即核对涉事原始发票与付款回单，确认重复支付的启动追回流程；30 日内上线系统级查重硬拦截。",
    },
    "keyword_red_flags": {
        "default_title": "部分报销摘要存在无票或非标准调账线索",
        "rating": "High",
        "control_area": "原始凭证与会计核算规范",
        "default_owner": "财务经理",
        "default_due": "2 个工作日内",
        "criteria": "会计核算与税务抵扣规定要求费用入账须附合法合规外部凭证，特殊调账需履行书面审批。",
        "cause": "前端提单及事后复核对无票补登、口头批准等例外事项缺乏刚性拦截与书面留痕要求。",
        "effect": "易引发企业所得税税前扣除风险，削弱会计信息可靠性并掩盖不合规支出。",
        "recommendation": "逐笔核实异常摘要凭证并限期补齐合规发票与书面审批；在报销系统增设敏感摘要强制复核规则。",
    },
    "split_approvals": {
        "default_title": "疑似拆分单据规避分级授权审批",
        "rating": "Medium",
        "control_area": "分级授权与审批控制",
        "default_owner": "财务总监及业务部门负责人",
        "default_due": "15 日内",
        "criteria": "分级授权矩阵要求同一事项或连续周期内对同一往来单位累计金额达审批阈值时须升级审批。",
        "cause": "审批系统仅按单笔金额触发授权流，未按“部门 + 往来单位 + 滑动时间窗口”汇总监控。",
        "effect": "高额支出可能绕过管理层把关，削弱预算控制有效性并增加利益输送隐患。",
        "recommendation": "补办跨日累计超阈单据的升级审批手续；在报销平台配置跨日合并金额预警与升级审批流。",
    },
    "near_threshold": {
        "default_title": "存在多笔紧贴审批权限线的卡线规避审批线索",
        "rating": "Medium",
        "control_area": "分级授权与审批控制",
        "default_owner": "业务部门负责人及财务主管",
        "default_due": "15 日内",
        "criteria": "企业费用审批制度要求严禁通过人为压低单笔金额至审批线下方的方式规避上级复核。",
        "cause": "审批流仅按固定金额线机械卡控，未对同部门同往来单位频繁落入权限线 90%–100% 区间的单据实施复核预警。",
        "effect": "可能导致多笔大额采购或招待支出持续绕过高级别授权复核，形成授权控制漏洞。",
        "recommendation": "核查涉事卡线凭证对应的真实合同与业务背景；对高频紧贴权限线单据增设二级抽核机制。",
    },
    "amount_outliers": {
        "default_title": "部分费用类别出现显著偏离日常区间的大额支出",
        "rating": "Medium",
        "control_area": "预算执行与成本合理性控制",
        "default_owner": "业务部门负责人",
        "default_due": "15 日内",
        "criteria": "企业预算与成本管理制度要求单笔大额异常支出须具备业务合同、比价记录及专项说明。",
        "cause": "费用审核未嵌入同类历史分布动态参考阈值，对极端高额交易缺少自动预警与复核机制。",
        "effect": "存在采购定价失当、超预算列支或费用归类错误风险，影响经营成本分析准确性。",
        "recommendation": "调阅大额异常波动交易的合同、比价单与验收依据完成合理性复核，并将类别动态阈值纳入月度监控。",
    },
    "timing_anomalies": {
        "default_title": "存在非工作日或期末集中入账现象",
        "rating": "Low",
        "control_area": "会计期间截止与入账时效控制",
        "default_owner": "财务核算岗",
        "default_due": "30 日内",
        "criteria": "权责发生制与截止性控制要求费用应在业务实际发生期间及时、规范提交审批与入账。",
        "cause": "部分业务部门习惯于月末集中提交或周末补录单据，系统未对异常时段大额提单提示复核。",
        "effect": "可能增加跨期费用确认失真或突击消耗预算风险，降低财务报表月度可比性。",
        "recommendation": "核查期末及非工作日大额单据的真实业务发生日期，明确月末结账前提单截止规范。",
    },
    "bank_reconciliation": {
        "default_title": "银企对账存在未达账项或实付金额差异",
        "rating": "High",
        "control_area": "资金支付与银企对账控制",
        "default_owner": "资金主管",
        "default_due": "2 个工作日内",
        "criteria": "货币资金内部控制规范要求定期核对账面支出与银行对账单，确保每笔资金流出均账实相符。",
        "cause": "存在账面已入账未实际付款、银行已划出漏记账或实付金额与审批单不一致的未及时清理事项。",
        "effect": "可能掩盖虚构报销、账外资金流出或付款差错，直接影响货币资金安全。",
        "recommendation": "立即逐笔排查有账无银、金额不符及有银无账差异，形成书面调节表并落实月度双人交叉对账。",
    },
}

_CATEGORY_ORDER = (
    "duplicate_claims",
    "keyword_red_flags",
    "bank_reconciliation",
    "split_approvals",
    "near_threshold",
    "amount_outliers",
    "timing_anomalies",
)


def _to_dec(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val.quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
    try:
        return Decimal(str(val).replace(",", "").strip()).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _extract_list(details: dict[str, Any], plural_key: str, singular_key: str) -> list[Any]:
    if plural_key in details and isinstance(details[plural_key], list):
        return list(details[plural_key])
    if singular_key in details and details[singular_key] is not None:
        return [details[singular_key]]
    return []


def map_overall_rating(total_score: int) -> tuple[str, str]:
    """根据累计 Finding 总分映射四大风格总体审计评级（中文, 英文）。"""
    if total_score == 0:
        return "满意", "Satisfactory"
    if total_score <= 6:
        return "基本满意", "Satisfactory"
    if total_score <= 15:
        return "基本满意（存在例外）", "Satisfactory with Exceptions"
    if total_score <= 39:
        return "需改进", "Needs Improvement"
    return "不满意（重大缺陷）", "Unsatisfactory"


def _index_expenses(
    expenses: list[dict[str, Any]] | None,
) -> tuple[dict[tuple[str, int], dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    exp_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    exp_list_by_vid: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not expenses:
        return exp_by_key, exp_list_by_vid
    for e in expenses:
        vid = str(e.get("voucher_id") or "").strip()
        if not vid:
            continue
        exp_list_by_vid[vid].append(e)
        row_num = e.get("row_number")
        if row_num is not None:
            try:
                exp_by_key[(vid, int(row_num))] = e
            except (TypeError, ValueError):
                pass
    return exp_by_key, exp_list_by_vid


def _resolve_alert_rows(
    details: dict[str, Any],
    exp_by_key: dict[tuple[str, int], dict[str, Any]],
    exp_list_by_vid: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    raw_vs = [str(v).strip() for v in _extract_list(details, "voucher_ids", "voucher_id") if v]
    raw_rs: list[int] = []
    for r in _extract_list(details, "row_numbers", "row_number"):
        try:
            raw_rs.append(int(r))
        except (TypeError, ValueError):
            pass

    matched: list[dict[str, Any]] = []
    seen_local: set[tuple[str, int]] = set()

    def _add(exp: dict[str, Any]) -> None:
        key = (str(exp.get("voucher_id") or "").strip(), int(exp.get("row_number", 0)))
        if key not in seen_local:
            seen_local.add(key)
            matched.append(exp)

    if raw_vs and raw_rs and len(raw_vs) == len(raw_rs):
        for vid, rn in zip(raw_vs, raw_rs):
            hit = exp_by_key.get((vid, rn))
            if hit is not None:
                _add(hit)
            else:
                for item in exp_list_by_vid.get(vid, ()):
                    _add(item)
        return matched

    if raw_vs and raw_rs:
        rset = set(raw_rs)
        for vid in dict.fromkeys(raw_vs):
            exact = [
                item for item in exp_list_by_vid.get(vid, ())
                if int(item.get("row_number", -1)) in rset
            ]
            for item in (exact if exact else exp_list_by_vid.get(vid, ())):
                _add(item)
        return matched

    for vid in dict.fromkeys(raw_vs):
        for item in exp_list_by_vid.get(vid, ()):
            _add(item)
    return matched


def _compute_voucher_dedup_amount(
    vouchers: list[str],
    alerts: list[dict[str, Any]],
    exp_by_key: dict[tuple[str, int], dict[str, Any]],
    exp_list_by_vid: dict[str, list[dict[str, Any]]],
) -> Decimal:
    seen_row_keys: set[tuple[str, int]] = set()
    seen_vouchers: set[str] = set()
    total = Decimal("0.00")
    for alert in alerts:
        details = alert.get("details") or {}
        a_vouchers = list(dict.fromkeys(str(v) for v in _extract_list(details, "voucher_ids", "voucher_id") if v))
        if a_vouchers and exp_list_by_vid:
            for exp in _resolve_alert_rows(details, exp_by_key, exp_list_by_vid):
                rkey = (str(exp.get("voucher_id") or "").strip(), int(exp.get("row_number", 0)))
                if rkey in seen_row_keys:
                    continue
                seen_row_keys.add(rkey)
                total += _to_dec(exp.get("amount", "0.00"))
        elif a_vouchers:
            new_vs = [v for v in a_vouchers if v not in seen_vouchers]
            if not new_vs:
                continue
            seen_vouchers.update(new_vs)
            if details.get("amount") is not None and len(a_vouchers) == 1:
                total += _to_dec(details["amount"])
            elif details.get("total_amount") is not None:
                total += _to_dec(details["total_amount"])
            elif isinstance(details.get("fingerprint"), dict) and details["fingerprint"].get("amount") is not None:
                total += _to_dec(details["fingerprint"]["amount"]) * Decimal(len(new_vs))
    return total.quantize(CENT_QUANT)


def build_structured_audit_report(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]] | None = None,
    reconciliation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """确定性构建符合四大（PwC / KPMG）规范的结构化内部审计报告骨架。"""
    batch_id = int(batch_info["id"])
    source_file = str(batch_info.get("source_file") or f"batch_{batch_id}.csv")
    imported_at = str(batch_info.get("imported_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"))
    year_str = imported_at[:4] if len(imported_at) >= 4 and imported_at[:4].isdigit() else "2026"
    report_no = f"LG-IA-{year_str}-{batch_id:04d}"

    total_rows = int(batch_info.get("total_rows", 0))
    clean_rows = int(batch_info.get("clean_rows", 0))
    dirty_rows = int(batch_info.get("dirty_rows", 0))
    clean_rate_dec = (
        (Decimal(clean_rows) / Decimal(total_rows) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if total_rows > 0
        else Decimal("100.0")
    )

    legal_total = sum(
        (_to_dec(d.get("total_amount", "0.00")) for d in summary),
        start=Decimal("0.00"),
    ).quantize(CENT_QUANT)

    exp_by_key, exp_list_by_vid = _index_expenses(expenses)

    # 按类别归并告警
    grouped_alerts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    all_seen_vouchers: set[str] = set()
    all_seen_row_keys: set[tuple[str, int]] = set()
    dept_risk_map: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))

    for alert in alerts:
        rule_name = str(alert.get("rule_name") or "unknown")
        cat_key = _RULE_CATEGORY_MAP.get(rule_name, rule_name)
        grouped_alerts[cat_key].append(alert)

        details = alert.get("details") or {}
        a_vs = [str(v) for v in _extract_list(details, "voucher_ids", "voucher_id") if v]
        if a_vs and exp_list_by_vid:
            for exp in _resolve_alert_rows(details, exp_by_key, exp_list_by_vid):
                vid = str(exp.get("voucher_id") or "").strip()
                rkey = (vid, int(exp.get("row_number", 0)))
                all_seen_vouchers.add(vid)
                if rkey not in all_seen_row_keys:
                    all_seen_row_keys.add(rkey)
                    dept = str(exp.get("department") or "未知部门")
                    dept_risk_map[dept] += _to_dec(exp.get("amount", "0.00"))
        else:
            for vid in a_vs:
                all_seen_vouchers.add(vid)

    dedup_risk = _compute_voucher_dedup_amount(
        list(all_seen_vouchers), alerts, exp_by_key, exp_list_by_vid
    )
    risk_ratio_dec = (
        (dedup_risk / legal_total * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        if legal_total > 0
        else Decimal("0.0")
    )

    top_risk_departments = [
        {"department": dept, "risk_amount": f"{amt:.2f}"}
        for dept, amt in sorted(dept_risk_map.items(), key=lambda pair: (-pair[1], pair[0]))[:2]
    ]

    # 构建标准 Findings（每类缺陷仅计 1 次分）
    findings: list[dict[str, Any]] = []
    action_plan: list[dict[str, Any]] = []
    rating_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    total_score = 0

    ordered_keys = [k for k in _CATEGORY_ORDER if k in grouped_alerts]
    for k in sorted(grouped_alerts.keys()):
        if k not in ordered_keys and k != "bank_reconciliation":
            ordered_keys.append(k)

    def _next_finding_id() -> str:
        return f"F-{len(findings) + 1:02d}"

    for cat_key in ordered_keys:
        cat_alerts = grouped_alerts[cat_key]
        spec = _CATEGORY_SPECS.get(
            cat_key,
            {
                "default_title": f"控制缺陷发现（{cat_key}）",
                "rating": "Medium",
                "control_area": "费用内部控制",
                "default_owner": "财务主管",
                "default_due": "15 日内",
                "criteria": "企业费用报销与财务内控制度。",
                "cause": "流程执行或系统校验存在薄弱环节。",
                "effect": "可能带来合规与财务风险。",
                "recommendation": "核实异常明细并完善对应控制规则。",
            },
        )
        rating = spec["rating"]
        score = RATING_SCORES[rating]
        rating_counts[rating.lower()] += 1
        total_score += score

        cat_vouchers: list[str] = []
        obs_rows: list[dict[str, Any]] = []
        review_counts = {"PENDING": 0, "CONFIRMED": 0, "FALSE_POSITIVE": 0}
        alert_ids: list[int] = []

        for al in cat_alerts:
            if al.get("id") is not None:
                alert_ids.append(int(al["id"]))
            rv_st = str(al.get("review_status") or "PENDING")
            if rv_st in review_counts:
                review_counts[rv_st] += 1
            else:
                review_counts["PENDING"] += 1

            details = al.get("details") or {}
            a_vs = [str(v) for v in _extract_list(details, "voucher_ids", "voucher_id") if v]
            a_rs = [int(r) for r in _extract_list(details, "row_numbers", "row_number") if r is not None]
            for v in a_vs:
                if v not in cat_vouchers:
                    cat_vouchers.append(v)

            # 组装精简结构化观察明细行（支持一证多行精准定位行号）
            resolved_exps = _resolve_alert_rows(details, exp_by_key, exp_list_by_vid)
            first_exp = resolved_exps[0] if resolved_exps else {}
            row_amt = (
                _to_dec(details["total_amount"])
                if details.get("total_amount") is not None
                else (
                    _to_dec(details["amount"])
                    if details.get("amount") is not None
                    else (
                        _to_dec(details["fingerprint"]["amount"]) * Decimal(len(a_vs) or 1)
                        if isinstance(details.get("fingerprint"), dict) and details["fingerprint"].get("amount") is not None
                        else sum((_to_dec(re_.get("amount", "0.00")) for re_ in resolved_exps), start=Decimal("0.00"))
                    )
                )
            )
            obs_rows.append(
                {
                    "date": str(first_exp.get("expense_date") or details.get("expense_date") or (details.get("group") or {}).get("expense_date") or "—"),
                    "vendor": str(first_exp.get("vendor") or details.get("vendor") or (details.get("fingerprint") or {}).get("vendor") or (details.get("group") or {}).get("vendor") or "—"),
                    "amount": f"{row_amt:.2f}",
                    "voucher_ids": a_vs,
                    "row_numbers": a_rs,
                    "summary": str(al.get("summary") or ""),
                }
            )

        finding_amt = _compute_voucher_dedup_amount(
            cat_vouchers, cat_alerts, exp_by_key, exp_list_by_vid
        )
        sample_ratio = (
            (Decimal(len(cat_vouchers)) / Decimal(clean_rows) * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            if clean_rows > 0
            else Decimal("0.0")
        )

        f_id = _next_finding_id()
        findings.append(
            {
                "finding_id": f_id,
                "category_key": cat_key,
                "title": spec["default_title"],
                "rating": rating,
                "score": score,
                "control_area": spec["control_area"],
                "alert_ids": alert_ids,
                "group_count": len(cat_alerts),
                "voucher_count": len(cat_vouchers),
                "voucher_ids": cat_vouchers,
                "sample_ratio_pct": f"{sample_ratio:.1f}%",
                "total_finding_amount": f"{finding_amt:.2f}",
                "observation_rows": obs_rows,
                "review_counts": review_counts,
                "criteria": spec["criteria"],
                "cause": spec["cause"],
                "effect": spec["effect"],
                "recommendation": spec["recommendation"],
                "owner": spec["default_owner"],
                "due_date": spec["default_due"],
            }
        )
        action_plan.append(
            {
                "finding_id": f_id,
                "rating": rating,
                "title": spec["default_title"],
                "action": spec["recommendation"],
                "owner": spec["default_owner"],
                "due_date": spec["default_due"],
            }
        )

    # 若已执行银企对账且存在差异项，额外归并生成 1 项银企对账发现
    recon_overview: dict[str, Any] | None = None
    if isinstance(reconciliation, dict) and isinstance(reconciliation.get("summary"), dict):
        rs = reconciliation["summary"]
        r_items = reconciliation.get("items") or []
        diff_items = [it for it in r_items if str(it.get("match_status", "")) != "MATCHED"]
        recon_overview = {
            "match_rate": f"{float(rs.get('match_rate', 0.0)):.1f}%",
            "book_total": f"{_to_dec(rs.get('book_total', '0.00')):.2f}",
            "bank_total": f"{_to_dec(rs.get('bank_total', '0.00')):.2f}",
            "book_only_count": int(rs.get("book_only_count", 0)),
            "book_only_amount": f"{_to_dec(rs.get('book_only_amount', '0.00')):.2f}",
            "bank_only_count": int(rs.get("bank_only_count", 0)),
            "bank_only_amount": f"{_to_dec(rs.get('bank_only_amount', '0.00')):.2f}",
            "mismatch_count": int(rs.get("mismatch_count", 0)),
        }
        if diff_items:
            has_high_diff = any(str(it.get("match_status", "")) in ("BOOK_ONLY", "AMOUNT_MISMATCH") for it in diff_items)
            spec = _CATEGORY_SPECS["bank_reconciliation"]
            rating = "High" if has_high_diff else "Medium"
            score = RATING_SCORES[rating]
            rating_counts[rating.lower()] += 1
            total_score += score

            diff_amt = sum(
                (
                    abs(_to_dec(it.get("diff_amount", "0.00")))
                    if str(it.get("match_status", "")) == "AMOUNT_MISMATCH"
                    else max(_to_dec(it.get("book_amount", "0.00")), _to_dec(it.get("bank_amount", "0.00")))
                    for it in diff_items
                ),
                start=Decimal("0.00"),
            ).quantize(CENT_QUANT)

            r_obs = [
                {
                    "date": str(it.get("expense_date") or it.get("tx_date") or "—"),
                    "vendor": str(it.get("vendor") or it.get("counterparty") or "—"),
                    "amount": f"{max(_to_dec(it.get('book_amount', '0.00')), _to_dec(it.get('bank_amount', '0.00'))):.2f}",
                    "voucher_ids": [str(it["voucher_id"])] if it.get("voucher_id") else [],
                    "row_numbers": [],
                    "summary": str(it.get("match_note") or it.get("match_status") or ""),
                }
                for it in diff_items
            ]
            r_vouchers = list(dict.fromkeys(str(it["voucher_id"]) for it in diff_items if it.get("voucher_id")))
            f_id = _next_finding_id()
            findings.append(
                {
                    "finding_id": f_id,
                    "category_key": "bank_reconciliation",
                    "title": spec["default_title"],
                    "rating": rating,
                    "score": score,
                    "control_area": spec["control_area"],
                    "alert_ids": [],
                    "group_count": len(diff_items),
                    "voucher_count": len(r_vouchers),
                    "voucher_ids": r_vouchers,
                    "sample_ratio_pct": "—",
                    "total_finding_amount": f"{diff_amt:.2f}",
                    "observation_rows": r_obs,
                    "review_counts": {"PENDING": len(diff_items), "CONFIRMED": 0, "FALSE_POSITIVE": 0},
                    "criteria": spec["criteria"],
                    "cause": spec["cause"],
                    "effect": spec["effect"],
                    "recommendation": spec["recommendation"],
                    "owner": spec["default_owner"],
                    "due_date": spec["default_due"],
                }
            )
            action_plan.append(
                {
                    "finding_id": f_id,
                    "rating": rating,
                    "title": spec["default_title"],
                    "action": spec["recommendation"],
                    "owner": spec["default_owner"],
                    "due_date": spec["default_due"],
                }
            )

    overall_cn, overall_en = map_overall_rating(total_score)

    positive_observations = [
        f"数据完整性校验有效率达 {clean_rate_dec:.1f}%（有效样本 {clean_rows} 笔，校验剔除 {dirty_rows} 条）。",
    ]
    if legal_total > 0 and dedup_risk < legal_total:
        compliant_amt = (legal_total - dedup_risk).quantize(CENT_QUANT)
        positive_observations.append(
            f"其余常规业务流程运行平稳，未检出规则异常的费用金额为 ¥{compliant_amt:,.2f}。"
        )
    if recon_overview is not None:
        positive_observations.append(
            f"已完成外部银行流水交叉印证，整体银企勾稽一致率为 {recon_overview['match_rate']}。"
        )

    scope_and_limitations = (
        "本报告基于上传的费用报销流水（及已关联的外部银行对账单）开展确定性规则筛查与抽样核验。"
        "由于数据范围局限于电子台账及系统规则范围，未涵盖纸质发票真伪查验、员工关联方穿透及线下实质性访谈，"
        "本报告不构成对被审计单位全部财务报表的全面审计意见。"
    )

    executive_summary: dict[str, Any] = {
        "report_no": report_no,
        "total_rows": total_rows,
        "clean_rows": clean_rows,
        "dirty_rows": dirty_rows,
        "clean_rate_pct": f"{clean_rate_dec:.1f}%",
        "legal_total_amount": f"{legal_total:.2f}",
        "dedup_risk_amount": f"{dedup_risk:.2f}",
        "risk_exposure_ratio": f"{risk_ratio_dec:.1f}%",
        "flagged_voucher_count": len(all_seen_vouchers),
        "rating_counts": rating_counts,
        "total_score": total_score,
        "overall_rating": overall_cn,
        "overall_rating_en": overall_en,
        "top_risk_departments": top_risk_departments,
        "reconciliation_overview": recon_overview,
    }

    if total_score == 0:
        management_summary = (
            f"本次专项核查共覆盖 {clean_rows} 笔有效样本，审计总体金额 ¥{legal_total:,.2f}，"
            "未检出重大控制缺陷或规则异常，整体内部控制评级为【满意】。"
        )
    else:
        management_summary = (
            f"本次专项核查共识别 {len(findings)} 项控制缺陷发现（累计风险积分 {total_score} 分），"
            f"整体内部控制评级为【{overall_cn}】。"
            f"审计总体金额 ¥{legal_total:,.2f}，按凭证去重后的例外事项涉及金额为 ¥{dedup_risk:,.2f}（占比 {risk_ratio_dec:.1f}%），"
            "建议管理层按整改行动计划限期落实整改。"
        )

    return {
        "report_no": report_no,
        "batch_id": batch_id,
        "source_file": source_file,
        "executive_summary": executive_summary,
        "management_summary": management_summary,
        "findings": findings,
        "action_plan": action_plan,
        "positive_observations": positive_observations,
        "scope_and_limitations": scope_and_limitations,
    }


def merge_llm_narrative_slots(
    structured_report: dict[str, Any],
    llm_slots: dict[str, Any],
) -> dict[str, Any]:
    """安全地将大模型生成的受控 JSON 短句填入 Finding 定性槽位（严禁篡改任何数字与评级）。"""
    if not isinstance(llm_slots, dict):
        return structured_report

    ms = llm_slots.get("management_summary")
    if isinstance(ms, str) and ms.strip():
        structured_report["management_summary"] = ms.strip()

    slot_by_id: dict[str, dict[str, Any]] = {}
    for item in llm_slots.get("findings") or []:
        if isinstance(item, dict) and item.get("finding_id"):
            slot_by_id[str(item["finding_id"])] = item

    action_by_id = {str(a["finding_id"]): a for a in structured_report.get("action_plan") or []}
    for finding in structured_report.get("findings") or []:
        f_id = str(finding["finding_id"])
        slot = slot_by_id.get(f_id)
        if not slot:
            continue
        for src_key, dst_key in (
            ("title", "title"),
            ("finding_title", "title"),
            ("criteria", "criteria"),
            ("cause", "cause"),
            ("effect", "effect"),
            ("recommendation", "recommendation"),
        ):
            val = slot.get(src_key)
            if isinstance(val, str) and val.strip():
                finding[dst_key] = val.strip()
        if f_id in action_by_id:
            action_by_id[f_id]["title"] = finding["title"]
            action_by_id[f_id]["action"] = finding["recommendation"]

    return structured_report


def render_standard_audit_markdown(structured_report: dict[str, Any]) -> str:
    """将结构化四大标准内审报告确定性渲染为清爽专业中文 Markdown（供下载与兼容展示）。"""
    es = structured_report["executive_summary"]
    findings = structured_report.get("findings") or []
    rc = es["rating_counts"]

    lines: list[str] = [
        f"#### 一、管理层摘要与总体评级",
        f"- **总体内部控制评级**：{es['overall_rating']}（{es['overall_rating_en']} · 累计风险积分 {es['total_score']} 分）",
        f"- **缺陷分布**：重大（Critical）{rc['critical']} 项 · 高风险（High）{rc['high']} 项 · 中风险（Medium）{rc['medium']} 项 · 低风险（Low）{rc['low']} 项",
        f"- **核心敞口**：审计总体金额 ¥{_to_dec(es['legal_total_amount']):,.2f}，去重例外事项金额 ¥{_to_dec(es['dedup_risk_amount']):,.2f}（占 {es['risk_exposure_ratio']}），数据完整性剔除 {es['dirty_rows']} 条",
        "",
        structured_report.get("management_summary", ""),
        "",
        "#### 二、主要审计发现与 4C 分析",
    ]

    if not findings:
        lines.append("本批次未检出规则异常。")
    else:
        for f in findings:
            lines.extend(
                [
                    "",
                    f"**{f['finding_id']}｜{f['title']}（{f['rating']} · {f['score']} 分）**",
                    f"- **控制领域**：{f['control_area']} ｜ **涉及组数**：{f['group_count']} 组 ｜ **去重金额**：¥{_to_dec(f['total_finding_amount']):,.2f}",
                    f"- **审计标准（Criteria）**：{f['criteria']}",
                    f"- **事实概述（Condition）**：累计涉及 {f['voucher_count']} 张凭证（占有效样本 {f['sample_ratio_pct']}），核查证据见附表。",
                    f"- **成因分析（Cause）**：{f['cause']}",
                    f"- **风险影响（Consequence）**：{f['effect']}",
                    f"- **整改建议**：{f['recommendation']}",
                ]
            )

    lines.extend(["", "#### 三、管理层整改行动计划"])
    action_plan = structured_report.get("action_plan") or []
    if action_plan:
        lines.append("| 编号 | 风险等级 | 控制缺陷 | 整改动作 | 责任岗位 | 完成时限 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for a in action_plan:
            lines.append(
                f"| {a['finding_id']} | {a['rating']} | {a['title']} | {a['action']} | {a['owner']} | {a['due_date']} |"
            )
    else:
        lines.append("本批次无须整改事项。")

    lines.extend(["", "#### 四、积极观察与审计固有局限"])
    for p in structured_report.get("positive_observations") or []:
        lines.append(f"- {p}")
    lines.append("")
    lines.append(f"**审计范围与局限性说明**：{structured_report.get('scope_and_limitations', '')}")

    return "\n".join(lines)
