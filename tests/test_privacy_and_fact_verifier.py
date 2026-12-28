"""外发三层脱敏、AI 确定性后置事实核查护栏与对抗幻觉拦截测试套件（全离线）。"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v34_guardrail
from src.api import app, get_db_path, get_llm_client
from src.fact_verifier import build_fact_whitelist, verify_report_facts
from src.privacy import AuditSanitizer
from src.reporter import _build_audit_payload, generate_batch_report


class _ScriptedFakeLLM:
    def __init__(self, responses: list[str], model_name: str = "scripted-fake-llm") -> None:
        self._responses = list(responses)
        self._model_name = model_name
        self.call_count = 0
        self.received_user_prompts: list[str] = []

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.call_count += 1
        self.received_user_prompts.append(user_prompt)
        idx = min(self.call_count - 1, len(self._responses) - 1)
        return self._responses[idx]


class _CapturingFakeLLM:
    model_name = "mock-enterprise-llm"

    def __init__(self, reply_text: str | None = None) -> None:
        self.calls = 0
        self.captured_system_prompts: list[str] = []
        self.captured_user_prompts: list[str] = []
        self._reply_text = reply_text

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        self.captured_system_prompts.append(system_prompt)
        self.captured_user_prompts.append(user_prompt)
        if self._reply_text is not None:
            return self._reply_text
        return json.dumps(
            {
                "management_summary": "部门_01 与 往来单位_01 涉及异常凭证需重点核查。",
                "findings": {},
                "positive_observations": ["其余费用类别样本完整。"],
                "scope_and_limitations": "仅针对本次导入流水范围开展核查。",
            },
            ensure_ascii=False,
        )


def _sample_context() -> tuple[dict, list[dict], list[dict]]:
    batch_info = {
        "id": 12,
        "source_file": "sample.csv",
        "imported_at": "2026-12-26T00:00:00+00:00",
        "total_rows": 200,
        "clean_rows": 197,
        "dirty_rows": 3,
    }
    summary = [
        {"department": "市场部", "expense_count": 2, "total_amount": Decimal("5300.00")},
        {"department": "销售部", "expense_count": 2, "total_amount": Decimal("2560.00")},
    ]
    alerts = [
        {
            "rule_name": "split_approvals_window",
            "summary": "2026-03-10 ~ 2026-03-12 市场部 2 笔合计 5300.00",
            "details": {
                "total_amount": Decimal("5300.00"),
                "threshold": Decimal("5000.00"),
                "voucher_ids": ["V2026-0140", "V2026-0145"],
                "row_numbers": [141, 146],
            },
        },
        {
            "rule_name": "duplicate_claims",
            "summary": "2026-01-12 携程商旅 金额 1280.00 重复 2 次",
            "details": {
                "fingerprint": {"amount": Decimal("1280.00")},
                "voucher_ids": ["V2026-0023", "V2026-0024"],
                "row_numbers": [24, 25],
            },
        },
    ]
    return batch_info, summary, alerts


def test_clean_compliant_report_passes_on_first_attempt() -> None:
    """正常合规报告 1 次调用直接 PASSED，准确统计核验数量。"""
    batch_info, summary, alerts = _sample_context()
    fake = _ScriptedFakeLLM(
        [
            "## 审计简报\n"
            "- 市场部跨日拆单合计 ¥5,300.00 [凭证 V2026-0140、V2026-0145 / 第 141、146 行]。\n"
            "- 销售部重复报销 1,280.00 元 [凭证 V2026-0023、V2026-0024 / 第 24、25 行]。"
        ]
    )
    result = generate_batch_report(batch_info, summary, alerts, fake)
    ver = result["verification"]

    assert fake.call_count == 1
    assert ver["status"] == "PASSED"
    assert ver["attempts"] == 1
    assert ver["checked_vouchers_count"] == 4
    assert ver["checked_rows_count"] == 4
    assert ver["checked_amounts_count"] == 2
    assert ver["issues"] == []


def test_false_positive_immunity_for_dates_lists_counts_and_versions() -> None:
    """防误伤测试：含日期、序号、天数、笔数、百分比、版本号的正常简报零误拦截。"""
    batch_info, summary, alerts = _sample_context()
    whitelist = build_fact_whitelist(
        {"batch_info": batch_info, "department_summary": summary, "alerts": alerts}
    )
    report_text = (
        "# LedgerGuard v5.0 风险简报\n"
        "1. 排查区间：2026-03-10 至 2026-03-12（3 天窗口），共抽查 200 条记录。\n"
        "2. 整体有效率 98.5%，其中 5 笔高风险记录需重点复核。\n"
        "3. 总体金额 ¥7,860.00，拆单合计 ¥5,300.00（审批阈值 5000.00 元）[凭证 V2026-0140 / 第 141 行]。\n"
    )
    check = verify_report_facts(report_text, whitelist)
    assert check["passed"] is True
    assert check["issues"] == []


def test_hallucination_intercepted_and_auto_corrected() -> None:
    """初稿篡改金额（5800）+ 编造凭证号（V2026-9999），护栏拦截并重试纠偏为 CORRECTED。"""
    batch_info, summary, alerts = _sample_context()
    fake = _ScriptedFakeLLM(
        [
            "## 风险简报\n- 市场部拆单合计 ¥5,800.00 [凭证 V2026-9999 / 第 141 行]。",
            "## 风险简报\n- 市场部拆单合计 ¥5,300.00 [凭证 V2026-0140 / 第 141 行]。",
        ]
    )
    result = generate_batch_report(batch_info, summary, alerts, fake, max_correction_retries=1)
    ver = result["verification"]

    assert fake.call_count == 2
    assert "纠偏" in fake.received_user_prompts[1]
    assert "V2026-9999" in fake.received_user_prompts[1]
    assert ver["status"] == "CORRECTED"
    assert ver["attempts"] == 2
    assert ver["issues"] == []
    assert len(ver["initial_issues"]) == 2


def test_stubborn_hallucination_gracefully_flagged_without_500() -> None:
    """连续两次输出假行号第 888 行 -> 不崩溃，返回 FLAGGED 并精确点出 888。"""
    batch_info, summary, alerts = _sample_context()
    fake = _ScriptedFakeLLM(
        [
            "风险位于第 888 行 [凭证 V2026-0023]。",
            "依然错误引用第 888 行 [凭证 V2026-0023]。",
        ]
    )
    result = generate_batch_report(batch_info, summary, alerts, fake, max_correction_retries=1)
    ver = result["verification"]

    assert fake.call_count == 2
    assert ver["status"] == "FLAGGED"
    assert ver["attempts"] == 2
    assert any("888" in issue for issue in ver["issues"])


def test_adversarial_hallucination_suite_100_percent_interception() -> None:
    """10 组不同形态的对抗幻觉攻击集拦截率必须达到 100%，且正常样本 0 误杀。"""
    report = evaluate_v34_guardrail()
    assert report["adversarial_total"] >= 10
    assert report["adversarial_blocked"] == report["adversarial_total"]
    assert report["interception_rate"] == 1.0
    assert report["benign_false_blocks"] == 0


def test_fastapi_report_verification_field(tmp_path: Path) -> None:
    """FastAPI /report 返回 verification 字段并在发现篡改金额时自动纠偏。"""
    db_path = tmp_path / "verify_api.db"
    fake = _ScriptedFakeLLM(
        [
            "发现假金额 ¥99,999.00 [凭证 V002 / 第 3 行]。",
            "检测到重复报销 ¥1,280.00 [凭证 V002、V003 / 第 3、4 行]。",
        ]
    )
    app.dependency_overrides[get_db_path] = lambda: db_path
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        client = TestClient(app)
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "V001,2026-01-10,行政部,办公用品,晨光文具,,金额缺失",
                "V002,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,出差住宿",
                "V003,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,重复报销",
            ]
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("d.csv", csv_bytes, "text/csv")})
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        rep = client.post(f"/api/v1/batches/{batch_id}/report")
        assert rep.status_code == 200
        body = rep.json()
        assert body["verification"]["status"] == "CORRECTED"
        assert body["verification"]["attempts"] == 2
        assert len(body["verification"]["initial_issues"]) == 1
        assert body["verification"]["issues"] == []
    finally:
        app.dependency_overrides.clear()


def test_executive_summary_precomputed_and_whitelisted() -> None:
    """executive_summary 精确预计算 legal_total_amount 与去重 dedup_risk_amount 并自动入白名单。"""
    batch_info, summary, alerts = _sample_context()
    expenses = [
        {"voucher_id": "V2026-0140", "department": "市场部", "amount": Decimal("2700.00")},
        {"voucher_id": "V2026-0145", "department": "市场部", "amount": Decimal("2600.00")},
        {"voucher_id": "V2026-0023", "department": "销售部", "amount": Decimal("1280.00")},
        {"voucher_id": "V2026-0024", "department": "销售部", "amount": Decimal("1280.00")},
    ]
    alerts_dup = [
        *alerts,
        {
            "rule_name": "keyword_red_flags",
            "summary": "无票补登",
            "details": {"voucher_id": "V2026-0140", "row_number": 141, "amount": Decimal("2700.00")},
        },
    ]
    payload = _build_audit_payload(batch_info, summary, alerts_dup, expenses=expenses)
    es = payload["executive_summary"]
    assert es["legal_total_amount"] == "7860.00"
    assert es["dedup_risk_amount"] == "7860.00"
    assert es["risk_exposure_ratio"] == "100.0%"
    assert es["flagged_voucher_count"] == 4

    whitelist = build_fact_whitelist(payload)
    assert Decimal("7860.00") in whitelist["amounts"]

    fake = _ScriptedFakeLLM(
        [
            "#### 一、审计概况与依据\n本次核查覆盖 200 条报销记录，数据完整性剔除 3 条。\n"
            "#### 二、审计综合结论\n本批次评级为高风险，审计总体金额 ¥7,860.00，例外事项金额 ¥7,860.00（占 100.0%）。\n"
            "#### 三、主要审计发现\n- **审计事实**：拆单合计 ¥5,300.00 [凭证 V2026-0140、V2026-0145 / 第 141、146 行]。\n"
            "#### 四、分级审计整改建议\n- **1. 即时止损措施**：48 小时内暂停打款并补齐审批。"
        ]
    )
    res = generate_batch_report(batch_info, summary, alerts_dup, fake, expenses=expenses)
    assert res["verification"]["status"] == "PASSED"
    assert fake.call_count == 1


def test_sanitizer_prefix_collision_and_roundtrip() -> None:
    """验证 往来单位_1 与 往来单位_10 同前缀还原绝不串位。"""
    sanitizer = AuditSanitizer(strip_raw_notes=True)
    sanitizer.register_custom_mapping("往来单位_1", "甲科技股份有限公司")
    sanitizer.register_custom_mapping("往来单位_10", "乙咨询集团有限公司")
    sanitizer.register_custom_mapping("部门_1", "市场部")
    sanitizer.register_custom_mapping("部门_10", "资金管理部")

    masked_text = "部门_10 向 往来单位_10 付款，另 部门_1 向 往来单位_1 付款。"
    restored = sanitizer.restore_text(masked_text)

    assert restored == "资金管理部 向 乙咨询集团有限公司 付款，另 市场部 向 甲科技股份有限公司 付款。"
    assert "往来单位_" not in restored
    assert "部门_" not in restored
    assert sanitizer.find_unresolved_tokens(restored) == []


def test_cloud_masked_strips_real_entities_and_raw_notes_and_offline_docx(
    tmp_path: Path, monkeypatch
) -> None:
    """外发 JSON 严禁出现真实单位名/部门名/原始摘要；无 Key 离线模式零网络出 Word。"""
    db_path = tmp_path / "privacy_offline.db"
    fake_llm = _CapturingFakeLLM()
    app.dependency_overrides[get_db_path] = lambda: db_path
    app.dependency_overrides[get_llm_client] = lambda: fake_llm

    secret_vendor = "星辰绝密供应链有限公司"
    secret_dept = "战略投资核心部"
    secret_note = "无票绝密内部回扣备忘录XYZ999"

    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            f"V901,2026-03-02,{secret_dept},咨询服务,{secret_vendor},1880.00,{secret_note}",
            f"V902,2026-03-02,{secret_dept},咨询服务,{secret_vendor},1880.00,{secret_note}",
        ]
    ).encode("utf-8")

    try:
        client = TestClient(app)
        up = client.post(
            "/api/v1/audit/upload?enable_keyword_rules=true",
            files={"file": ("secret.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        rep = client.post(f"/api/v1/batches/{batch_id}/report?report_mode=cloud_masked")
        assert rep.status_code == 200
        body = rep.json()
        assert fake_llm.calls == 1
        outbound_prompt = fake_llm.captured_user_prompts[0]
        assert secret_vendor not in outbound_prompt
        assert secret_dept not in outbound_prompt
        assert secret_note not in outbound_prompt
        assert "往来单位_01" in outbound_prompt
        assert "部门_01" in outbound_prompt

        assert body["report_mode_used"] == "cloud_masked"
        assert body["sanitized_entities_count"] >= 2
        assert secret_vendor in body["report_markdown"] or secret_dept in body["report_markdown"]

        calls_before_offline = fake_llm.calls
        off_rep = client.post(f"/api/v1/batches/{batch_id}/report?report_mode=offline")
        assert off_rep.status_code == 200
        off_body = off_rep.json()
        assert fake_llm.calls == calls_before_offline
        assert off_body["report_mode_used"] == "offline"
        assert off_body["structured_report"] is not None

        docx_resp = client.post("/api/v1/reports/export-docx", json=off_body)
        assert docx_resp.status_code == 200
        assert docx_resp.content[:2] == b"PK"

        monkeypatch.setenv("LLM_API_KEY", "sk-super-secret-never-leak-12345")
        caps = client.get("/api/v1/reports/capabilities")
        assert caps.status_code == 200
        assert "sk-super-secret" not in caps.text
        assert caps.json()["offline_available"] is True
        assert caps.json()["cloud_masked_available"] is True
    finally:
        app.dependency_overrides.clear()

    monkeypatch.setenv("LLM_API_KEY", "")
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client_default = TestClient(app)
        auto_off = client_default.post(f"/api/v1/batches/{batch_id}/report?report_mode=auto")
        assert auto_off.status_code == 200
        assert auto_off.json()["report_mode_used"] == "offline"
    finally:
        app.dependency_overrides.clear()
