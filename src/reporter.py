"""可溯源风险简报编排层（v3.4）：纯函数 Prompt 构建 + 证据提取 + 确定性事实核查护栏与自动纠偏。

核心原则：
- 大模型只负责“翻译”确定性审计结果，严禁参与金额计算、加总或重新判断异常。
- 所有证据引用 `evidence_refs` 直接从数据库告警记录确定性提取，不受模型输出影响。
- 生成后由 `src/fact_verifier.py` 强制核验凭证号、行号与金额；发现幻觉自动触发纠偏重试。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.fact_verifier import build_fact_whitelist, verify_report_facts
from src.llm_client import LLMClient

SYSTEM_PROMPT = """你是严谨的财务审计简报撰写助手，必须严格遵守以下 4 条零幻觉铁律：
1. 你只负责把输入 JSON 中的确定性审计结果翻译成管理层易读的中文 Markdown 风险简报；
2. 严禁重新计算、加总或推算任何金额和百分比，所有数字必须与输入 JSON 完全一致；
3. 提及每一条具体风险时，必须用括号显式标注输入中给出的凭证号和原始行号（例如 `[凭证 V0012 / 第 15 行]`）；
4. 输入 JSON 中未出现的风险严禁编造；若告警列表为空，直接输出“本批次未检出规则异常”，不要强行找问题。"""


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


def _build_audit_payload(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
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
) -> tuple[str, str]:
    """纯函数：构建防幻觉 system_prompt 与结构化 JSON user_prompt（严禁传原始 CSV）。"""
    payload = _build_audit_payload(batch_info, summary, alerts)
    json_text = json.dumps(payload, default=str, ensure_ascii=False, indent=2)
    user_prompt = (
        "请严格依据以下 JSON 数据撰写本批次的中文 Markdown 风险简报：\n\n"
        f"```json\n{json_text}\n```"
    )
    return SYSTEM_PROMPT, user_prompt


def _build_correction_prompt(base_user_prompt: str, issues: list[str]) -> str:
    bullet_issues = "\n".join(f"- {issue}" for issue in issues)
    return (
        f"{base_user_prompt}\n\n"
        "【系统确定性核验纠偏指令】你上一版初稿存在以下未在输入 JSON 中出现或被篡改的事实错误：\n"
        f"{bullet_issues}\n\n"
        "请立即重写完整简报：严格仅引用上述 JSON 中真实存在的金额、凭证号与原始行号，"
        "严禁自行重算、四舍五入或编造任何未给出的编号与金额。"
    )


def generate_batch_report(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    llm_client: LLMClient,
    enable_fact_check: bool = True,
    max_correction_retries: int = 1,
) -> dict[str, Any]:
    """编排函数：提取证据 -> 构造 Prompt -> 调用 LLM -> 后置确定性事实核查与自动纠偏重试。"""
    evidence_refs = extract_evidence_refs(alerts)
    audit_payload = _build_audit_payload(batch_info, summary, alerts)
    audit_payload["evidence_refs"] = evidence_refs
    system_prompt, user_prompt = build_report_prompts(batch_info, summary, alerts)

    report_markdown = llm_client.generate_report(system_prompt, user_prompt)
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
        check = verify_report_facts(report_markdown, whitelist)

        if check["passed"]:
            status = "PASSED"
        else:
            initial_issues = list(check["issues"])
            retries_left = max(0, int(max_correction_retries))
            while not check["passed"] and retries_left > 0:
                correction_prompt = _build_correction_prompt(user_prompt, check["issues"])
                report_markdown = llm_client.generate_report(system_prompt, correction_prompt)
                attempts += 1
                retries_left -= 1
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
    }
