"""可溯源风险简报编排层（v0.4）：纯函数 Prompt 构建 + 证据提取 + LLM 编排。

核心原则：
- 大模型只负责“翻译”确定性审计结果，严禁参与金额计算、加总或重新判断异常。
- 所有证据引用 `evidence_refs` 直接从数据库告警记录确定性提取，不受模型输出影响。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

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


def build_report_prompts(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> tuple[str, str]:
    """纯函数：构建防幻觉 system_prompt 与结构化 JSON user_prompt（严禁传原始 CSV）。"""
    payload = {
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
    json_text = json.dumps(payload, default=str, ensure_ascii=False, indent=2)
    user_prompt = (
        "请严格依据以下 JSON 数据撰写本批次的中文 Markdown 风险简报：\n\n"
        f"```json\n{json_text}\n```"
    )
    return SYSTEM_PROMPT, user_prompt


def generate_batch_report(
    batch_info: dict[str, Any],
    summary: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    llm_client: LLMClient,
) -> dict[str, Any]:
    """编排函数：提取确定性证据 -> 构造 Prompt -> 调用 LLM -> 组装完整报告结果。"""
    evidence_refs = extract_evidence_refs(alerts)
    system_prompt, user_prompt = build_report_prompts(batch_info, summary, alerts)
    report_markdown = llm_client.generate_report(system_prompt, user_prompt)
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    return {
        "batch_id": int(batch_info["id"]),
        "source_file": str(batch_info["source_file"]),
        "model": str(llm_client.model_name),
        "alert_count": len(alerts),
        "report_markdown": report_markdown,
        "evidence_refs": evidence_refs,
        "generated_at": generated_at,
    }
