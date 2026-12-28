"""可溯源内部审计报告编排层（v3.5）：中国内部审计具体准则第 2201 号 + 4C 发现法 + 确定性事实核查护栏。

核心原则：
- 所有汇总金额、去重风险敞口与占比均由 Python `Decimal` 确定性预计算写入 `executive_summary`，
  大模型严禁重新计算或编造任何数字。
- 所有证据引用 `evidence_refs` 直接从数据库告警记录确定性提取，不受模型输出影响。
- 生成后由 `src/fact_verifier.py` 强制核验凭证号、行号与金额；发现幻觉自动触发纠偏重试。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

from src.audit_report_builder import (
    build_structured_audit_report,
    merge_llm_narrative_slots,
    render_standard_audit_markdown,
)
from src.fact_verifier import build_fact_whitelist, verify_report_facts, verify_structured_findings
from src.llm_client import LLMClient
from src.privacy import AuditSanitizer

CENT_QUANT = Decimal("0.01")

_HIGH_SEVERITY_RULES = frozenset(
    {"duplicate_claims", "amount_outliers", "keyword_red_flags"}
)

SYSTEM_PROMPT = """你是资深注册内部审计师，严格遵循《中国内部审计具体准则第 2201 号——审计报告》与 4C 审计发现法（标准 Criteria、事实 Condition、成因 Cause、影响/建议 Consequence），将输入 JSON 中的确定性审计数据撰写为严谨、精炼的正式中文内部审计报告正文。

【零幻觉与格式硬性禁令】
1. 严禁重新计算、加总或推算任何金额和百分比，所有金额与占比必须直接引用输入 JSON（尤其是 `executive_summary`）中的精确值；
2. 提及每一条具体风险时，必须显式标注输入中给出的凭证号和原始行号（例如 `[凭证 V0012 / 第 15 行]`）；
3. 输入 JSON 中未出现的风险严禁编造；若告警列表为空，直接输出“本批次未检出规则异常”，不要强行找问题；
4. 严禁输出 `#` 一级大标题、`##` 二级大标题和 `###` 三级标题——报告总标题与编号已由系统公文页眉固定展示，小节标题统一且仅使用 `####`；
5. 严禁输出“批次概况表”（批次编号、来源文件、ISO 时间戳）及全量“部门费用汇总表”；
6. 严禁使用“干净行数”“异常行数”“脏数据”“口径”“降噪”“护栏”“幻觉”“高危/中危”“红旗词”“加强管理、提高意识”等非审计专业词汇；统一使用“有效样本”“数据校验剔除”“审计发现”“例外事项”“控制缺陷”“高风险/中风险”“支持性审计证据”“未达账项”。

【固定四段专业内审结构（全文控制在 500–900 字，高密度干货）】
#### 一、审计概况与依据
用 3 句以内概括样本范围、数据完整性校验剔除条数、启用的审计程序及依据的企业费用报销内控与财务审批制度。

#### 二、审计综合结论
结论先行：首句直接给出风险评级（高风险 / 中风险 / 低风险），并准确引用 `executive_summary` 中的审计总体金额、按凭证去重后的例外事项涉及金额与占比（若存在银企对账结果则一并概述银企勾稽率与主要差异金额）。

#### 三、主要审计发现
按风险性质归并为 2–4 条重点发现，禁止流水账罗列。每条发现严格包含以下 4C 要素：
- **审计事实**：准确引用凭证号、原始行号与金额（同类多组时用简洁 Markdown 表格呈现）；
- **违反标准**：对应违反的内控审批、原始凭证或资金管理要求；
- **成因分析**：制度执行、流程卡控或人员操作层面的具体原因；
- **风险影响**：量化资金损失、税务合规或舞弊风险敞口。

#### 四、分级审计整改建议
- **1. 即时止损措施（48 小时内）**：明确责任岗位（如财务核算岗、部门负责人）与具体追责/拦截/补票动作；
- **2. 长效内控完善（30 日内）**：落到 ERP/报销系统刚性规则、审批授权矩阵与月度银企交叉复核机制。"""


def _to_decimal(val: Any) -> Decimal:
    if isinstance(val, Decimal):
        return val.quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
    try:
        return Decimal(str(val).replace(",", "").strip()).quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _extract_list_field(details: dict[str, Any], plural_key: str, singular_key: str) -> list[Any]:
    """兼容复数列表字段（如 voucher_ids）与单数字段（如 voucher_id）。"""
    if plural_key in details and isinstance(details[plural_key], list):
        return list(details[plural_key])
    if singular_key in details and details[singular_key] is not None:
        return [details[singular_key]]
    return []


def extract_evidence_refs(alerts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """纯函数：从数据库告警列表中确定性地提取不可篡改的溯源证据清单。"""
    refs: list[dict[str, Any]] = []
    for alert in alerts:
        details = alert.get("details") or {}
        voucher_ids = [
            str(v) for v in _extract_list_field(details, "voucher_ids", "voucher_id")
        ]
        row_numbers = [
            int(r) for r in _extract_list_field(details, "row_numbers", "row_number")
        ]
        refs.append(
            {
                "rule_name": str(alert["rule_name"]),
                "summary": str(alert["summary"]),
                "voucher_ids": voucher_ids,
                "row_numbers": row_numbers,
            }
        )
    return refs


def _index_expenses(
    expenses: list[dict[str, Any]] | None,
) -> tuple[dict[tuple[str, int], dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """同时按 (voucher_id, row_number) 与 voucher_id -> list 索引流水，兼容一证多行分录。"""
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


def _resolve_alert_expense_rows(
    details: dict[str, Any],
    exp_by_key: dict[tuple[str, int], dict[str, Any]],
    exp_list_by_vid: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """根据告警 details 中的凭证号与行号，精准定位受影响的明细行（支持一证多行不覆盖）。"""
    raw_vouchers = [str(v).strip() for v in _extract_list_field(details, "voucher_ids", "voucher_id") if v]
    raw_rows: list[int] = []
    for r in _extract_list_field(details, "row_numbers", "row_number"):
        try:
            raw_rows.append(int(r))
        except (TypeError, ValueError):
            pass

    matched: list[dict[str, Any]] = []
    seen_local: set[tuple[str, int]] = set()

    def _add(exp: dict[str, Any]) -> None:
        key = (str(exp.get("voucher_id") or "").strip(), int(exp.get("row_number", 0)))
        if key not in seen_local:
            seen_local.add(key)
            matched.append(exp)

    if raw_vouchers and raw_rows and len(raw_vouchers) == len(raw_rows):
        for vid, rn in zip(raw_vouchers, raw_rows):
            hit = exp_by_key.get((vid, rn))
            if hit is not None:
                _add(hit)
            else:
                for item in exp_list_by_vid.get(vid, ()):
                    _add(item)
        return matched

    if raw_vouchers and raw_rows:
        row_set = set(raw_rows)
        for vid in dict.fromkeys(raw_vouchers):
            exact_hits = [
                item for item in exp_list_by_vid.get(vid, ())
                if int(item.get("row_number", -1)) in row_set
            ]
            if exact_hits:
                for item in exact_hits:
                    _add(item)
            else:
                for item in exp_list_by_vid.get(vid, ()):
                    _add(item)
        return matched

    for vid in dict.fromkeys(raw_vouchers):
        for item in exp_list_by_vid.get(vid, ()):
            _add(item)
    return matched


def _build_executive_summary(
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]] | None = None,
    reconciliation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """纯 Decimal 确定性预计算审计管理层核心汇总指标（同步自动进入 fact_verifier 白名单）。"""
    legal_total = sum(
        (_to_decimal(d.get("total_amount", "0.00")) for d in summary),
        start=Decimal("0.00"),
    ).quantize(CENT_QUANT)

    exp_by_key, exp_list_by_vid = _index_expenses(expenses)

    seen_row_keys: set[tuple[str, int]] = set()
    seen_vouchers: set[str] = set()
    dedup_risk = Decimal("0.00")
    dept_risk_amt: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    rule_counter: Counter[str] = Counter()
    high_cnt = 0
    medium_cnt = 0

    for alert in alerts:
        rule_name = str(alert.get("rule_name") or "unknown")
        rule_counter[rule_name] += 1
        if rule_name in _HIGH_SEVERITY_RULES:
            high_cnt += 1
        else:
            medium_cnt += 1

        details = alert.get("details") or {}
        vouchers = list(dict.fromkeys(str(v) for v in _extract_list_field(details, "voucher_ids", "voucher_id") if v))

        if vouchers and exp_list_by_vid:
            matched_rows = _resolve_alert_expense_rows(details, exp_by_key, exp_list_by_vid)
            for exp in matched_rows:
                vid = str(exp.get("voucher_id") or "").strip()
                rn = int(exp.get("row_number", 0))
                rkey = (vid, rn)
                if rkey in seen_row_keys:
                    continue
                seen_row_keys.add(rkey)
                seen_vouchers.add(vid)
                amt = _to_decimal(exp.get("amount", "0.00"))
                dedup_risk += amt
                dept = str(exp.get("department") or "未知部门")
                dept_risk_amt[dept] += amt
        elif vouchers:
            new_vouchers = [v for v in vouchers if v not in seen_vouchers]
            if not new_vouchers:
                continue
            seen_vouchers.update(new_vouchers)
            est = Decimal("0.00")
            if details.get("amount") is not None and len(vouchers) == 1:
                est = _to_decimal(details["amount"])
            elif details.get("total_amount") is not None:
                est = _to_decimal(details["total_amount"])
            elif isinstance(details.get("fingerprint"), dict) and details["fingerprint"].get("amount") is not None:
                est = _to_decimal(details["fingerprint"]["amount"]) * Decimal(len(new_vouchers))
            dedup_risk += est
            fallback_dept = str(
                details.get("department")
                or (details.get("group") or {}).get("department")
                or "未知部门"
            )
            dept_risk_amt[fallback_dept] += est

    dedup_risk = dedup_risk.quantize(CENT_QUANT)
    if legal_total > 0:
        ratio = (dedup_risk / legal_total * Decimal("100")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        ratio_str = f"{ratio:.1f}%"
    else:
        ratio_str = "0.0%"

    top_risk_departments = [
        {"department": dept, "risk_amount": f"{amt:.2f}"}
        for dept, amt in sorted(dept_risk_amt.items(), key=lambda pair: (-pair[1], pair[0]))[:2]
    ]

    exec_summary: dict[str, Any] = {
        "legal_total_amount": f"{legal_total:.2f}",
        "dedup_risk_amount": f"{dedup_risk:.2f}",
        "risk_exposure_ratio": ratio_str,
        "flagged_voucher_count": len(seen_vouchers),
        "high_alert_count": high_cnt,
        "medium_alert_count": medium_cnt,
        "rule_breakdown": dict(rule_counter),
        "top_risk_departments": top_risk_departments,
    }

    if isinstance(reconciliation, dict) and isinstance(reconciliation.get("summary"), dict):
        rs = reconciliation["summary"]
        exec_summary["reconciliation_overview"] = {
            "match_rate": f"{float(rs.get('match_rate', 0.0)):.1f}%",
            "book_total": f"{_to_decimal(rs.get('book_total', '0.00')):.2f}",
            "bank_total": f"{_to_decimal(rs.get('bank_total', '0.00')):.2f}",
            "book_only_count": int(rs.get("book_only_count", 0)),
            "book_only_amount": f"{_to_decimal(rs.get('book_only_amount', '0.00')):.2f}",
            "bank_only_count": int(rs.get("bank_only_count", 0)),
            "bank_only_amount": f"{_to_decimal(rs.get('bank_only_amount', '0.00')):.2f}",
            "mismatch_count": int(rs.get("mismatch_count", 0)),
        }

    return exec_summary


def _build_audit_payload(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]] | None = None,
    reconciliation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "batch_info": {
            "batch_id": batch_info["id"],
            "source_file": batch_info["source_file"],
            "imported_at": batch_info.get("imported_at", ""),
            "total_rows": batch_info["total_rows"],
            "clean_rows": batch_info["clean_rows"],
            "dirty_rows": batch_info["dirty_rows"],
        },
        "executive_summary": _build_executive_summary(
            summary=summary,
            alerts=alerts,
            expenses=expenses,
            reconciliation=reconciliation,
        ),
        "department_summary": summary,
        "alerts": [
            {
                "rule_name": alert["rule_name"],
                "summary": alert["summary"],
                "details": alert.get("details", {}),
            }
            for alert in alerts
        ],
    }


def build_report_prompts(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    expenses: list[dict[str, Any]] | None = None,
    reconciliation: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """纯函数：构建标准内审 4C system_prompt 与含确定性预计算汇总的结构化 JSON user_prompt。"""
    payload = _build_audit_payload(
        batch_info,
        summary,
        alerts,
        expenses=expenses,
        reconciliation=reconciliation,
    )
    json_text = json.dumps(payload, default=str, ensure_ascii=False, indent=2)
    user_prompt = (
        "请严格依据以下确定性审计 JSON 数据，按《中国内部审计具体准则第 2201 号》固定四段结构（标题统一使用 `####`）撰写正式中文内部审计报告正文：\n\n"
        f"```json\n{json_text}\n```"
    )
    return SYSTEM_PROMPT, user_prompt


def _build_correction_prompt(base_user_prompt: str, issues: list[str]) -> str:
    bullet_issues = "\n".join(f"- {issue}" for issue in issues)
    return (
        f"{base_user_prompt}\n\n"
        "【交叉复核纠偏指令】上一版初稿存在以下与审计底稿数据不一致的表述：\n"
        f"{bullet_issues}\n\n"
        "请按《中国内部审计具体准则第 2201 号》书面审计语言立即重写完整报告：严格仅引用上述 JSON（含 `executive_summary`）中真实存在的金额、凭证号与原始行号，"
        "小节标题统一使用 `####`，严禁自行重算、四舍五入或编造任何未给出的编号与金额；严禁使用“脏数据”“口径”“降噪”“护栏”“幻觉”“高危/中危”“红旗词”等非审计专业词汇。"
    )


def _try_parse_json_slots(raw_text: str) -> dict[str, Any] | None:
    """安全尝试将大模型回复解析为受控 JSON 槽位字典；非 JSON（如旧版 Markdown 测试回复）返回 None。"""
    text = str(raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    if not (text.startswith("{") and text.endswith("}")):
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) and ("findings" in parsed or "management_summary" in parsed) else None


JSON_SLOTS_SYSTEM_PROMPT = """你是资深注册内部审计师，严格遵循《中国内部审计具体准则第 2201 号——审计报告》与 4C 审计发现法。请基于输入 JSON 中的确定性审计数据，仅返回一个合法的 JSON 对象（不要输出额外解释文字），用于填入系统已搭建好的结构化内部审计报告槽位。

返回 JSON 格式必须严格如下：
{
  "management_summary": "一段严谨精炼的管理层摘要，准确引用 executive_summary 中的金额与占比。",
  "findings": [
    {
      "finding_id": "F-01",
      "title": "控制缺陷标题",
      "criteria": "违反的内控审批、原始凭证或资金管理要求",
      "cause": "流程执行、制度卡控或人员操作层面的具体原因",
      "effect": "量化资金损失、税务合规或舞弊风险影响",
      "recommendation": "可执行、可落地的分级整改建议"
    }
  ]
}

硬性禁令：
1. 严禁重新计算、加总或编造任何金额、凭证号、行号与占比，仅直接引用输入 JSON 中已有的精确值；
2. 严禁使用“脏数据”“口径”“降噪”“护栏”“幻觉”“高危/中危”“红旗词”等非审计专业词汇；
3. finding_id 必须与输入 `structured_findings_summary` 一一对应。"""


def _format_user_prompt_from_payload(payload: dict[str, Any]) -> str:
    json_text = json.dumps(payload, default=str, ensure_ascii=False, indent=2)
    return (
        "请严格依据以下确定性审计 JSON 数据，仅输出符合规定格式的 JSON 槽位对象（包含 management_summary 与 findings 数组）：\n\n"
        f"```json\n{json_text}\n```"
    )


def generate_batch_report(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    llm_client: LLMClient | None = None,
    enable_fact_check: bool = True,
    max_correction_retries: int = 1,
    expenses: list[dict[str, Any]] | None = None,
    reconciliation: dict[str, Any] | None = None,
    report_mode: str = "cloud_masked",
    strip_raw_notes: bool = True,
) -> dict[str, Any]:
    """编排函数：支持纯离线标准模板 / 三层脱敏云端辅助 / 本地私有模型，并执行确定性事实核查与还原。"""
    evidence_refs = extract_evidence_refs(alerts)
    structured_report = build_structured_audit_report(
        batch_info=batch_info,
        summary=summary,
        alerts=alerts,
        expenses=expenses,
        reconciliation=reconciliation,
    )
    audit_payload = _build_audit_payload(
        batch_info,
        summary,
        alerts,
        expenses=expenses,
        reconciliation=reconciliation,
    )
    audit_payload["evidence_refs"] = evidence_refs
    audit_payload["structured_findings_summary"] = [
        {
            "finding_id": f["finding_id"],
            "rating": f["rating"],
            "total_finding_amount": f["total_finding_amount"],
            "voucher_ids": f["voucher_ids"],
        }
        for f in structured_report.get("findings") or []
    ]

    effective_mode = report_mode if report_mode in ("offline", "cloud_masked", "local_llm") else "cloud_masked"

    # 模式 1：纯离线标准模板（零网络请求、零 Key 依赖）
    if effective_mode == "offline" or llm_client is None:
        report_markdown = render_standard_audit_markdown(structured_report)
        whitelist = build_fact_whitelist(audit_payload)
        check = verify_structured_findings(structured_report, whitelist)
        verification = {
            "status": "PASSED" if check["passed"] else "FLAGGED",
            "attempts": 1,
            "checked_vouchers_count": check["checked_vouchers_count"],
            "checked_rows_count": check["checked_rows_count"],
            "checked_amounts_count": check["checked_amounts_count"],
            "issues": list(check["issues"]),
            "initial_issues": [],
        }
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return {
            "batch_id": int(batch_info["id"]),
            "source_file": str(batch_info["source_file"]),
            "model": "offline-standard-template",
            "alert_count": len(alerts),
            "report_markdown": report_markdown,
            "evidence_refs": evidence_refs,
            "generated_at": generated_at,
            "verification": verification,
            "structured_report": structured_report,
            "report_mode_used": "offline",
            "sanitized_entities_count": 0,
        }

    # 模式 2 / 3：三层脱敏后外发（替换实体代号 + 剔除原始自由文本摘要）
    sanitizer = AuditSanitizer(strip_raw_notes=strip_raw_notes)
    raw_outbound_payload = _build_audit_payload(
        batch_info,
        summary,
        alerts,
        expenses=expenses,
        reconciliation=reconciliation,
    )
    raw_outbound_payload["structured_findings_summary"] = audit_payload["structured_findings_summary"]
    outbound_payload = sanitizer.sanitize_payload(raw_outbound_payload)
    system_prompt = JSON_SLOTS_SYSTEM_PROMPT
    user_prompt = _format_user_prompt_from_payload(outbound_payload)

    raw_output = llm_client.generate_report(system_prompt, user_prompt)
    restored_output = sanitizer.restore_text(raw_output)
    json_slots = _try_parse_json_slots(restored_output)
    if json_slots is not None:
        restored_slots = sanitizer.restore_structure(json_slots)
        structured_report = merge_llm_narrative_slots(structured_report, restored_slots)
        report_markdown = render_standard_audit_markdown(structured_report)
    else:
        report_markdown = restored_output

    attempts = 1
    initial_issues: list[str] = []

    if not enable_fact_check:
        verification = {
            "status": "SKIPPED",
            "attempts": attempts,
            "checked_vouchers_count": 0,
            "checked_rows_count": 0,
            "checked_amounts_count": 0,
            "issues": [],
            "initial_issues": [],
        }
    else:
        whitelist = build_fact_whitelist(audit_payload)
        check = (
            verify_structured_findings(structured_report, whitelist)
            if json_slots is not None
            else verify_report_facts(report_markdown, whitelist)
        )

        if check["passed"]:
            status = "PASSED"
        else:
            initial_issues = list(check["issues"])
            retries_left = max(0, int(max_correction_retries))
            while not check["passed"] and retries_left > 0:
                correction_prompt = _build_correction_prompt(user_prompt, check["issues"])
                raw_retry = llm_client.generate_report(system_prompt, correction_prompt)
                restored_retry = sanitizer.restore_text(raw_retry)
                attempts += 1
                retries_left -= 1
                retry_slots = _try_parse_json_slots(restored_retry)
                if retry_slots is not None:
                    structured_report = build_structured_audit_report(
                        batch_info=batch_info,
                        summary=summary,
                        alerts=alerts,
                        expenses=expenses,
                        reconciliation=reconciliation,
                    )
                    structured_report = merge_llm_narrative_slots(
                        structured_report,
                        sanitizer.restore_structure(retry_slots),
                    )
                    report_markdown = render_standard_audit_markdown(structured_report)
                    check = verify_structured_findings(structured_report, whitelist)
                else:
                    report_markdown = restored_retry
                    check = verify_report_facts(report_markdown, whitelist)

            status = "CORRECTED" if check["passed"] else "FLAGGED"

        verification = {
            "status": status,
            "attempts": attempts,
            "checked_vouchers_count": check["checked_vouchers_count"],
            "checked_rows_count": check["checked_rows_count"],
            "checked_amounts_count": check["checked_amounts_count"],
            "issues": list(check["issues"]),
            "initial_issues": initial_issues,
        }

    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return {
        "batch_id": int(batch_info["id"]),
        "source_file": str(batch_info["source_file"]),
        "model": str(llm_client.model_name),
        "alert_count": len(alerts),
        "report_markdown": report_markdown,
        "evidence_refs": evidence_refs,
        "generated_at": generated_at,
        "verification": verification,
        "structured_report": structured_report,
        "report_mode_used": effective_mode,
        "sanitized_entities_count": sanitizer.sanitized_entities_count,
    }
