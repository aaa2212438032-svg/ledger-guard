"""v3.4 AI 确定性后置事实核查护栏与对抗评测自动化测试（pytest，100% 离线 0 费用）。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v34_guardrail
from src.api import app, get_db_path, get_llm_client
from src.fact_verifier import build_fact_whitelist, verify_report_facts
from src.reporter import generate_batch_report


class ScriptedFakeLLM:
    """按预置脚本依次吐出指定回复的假大模型客户端（用于验证纠偏重试与降级兜底）。"""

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
    """场景 1：正常合规报告 1 次调用直接 PASSED，准确统计核验数量。"""
    batch_info, summary, alerts = _sample_context()
    fake = ScriptedFakeLLM(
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
    """场景 2：防误伤测试——含日期、序号、天数、笔数、百分比、版本号的正常简报零误拦截。"""
    batch_info, summary, alerts = _sample_context()
    whitelist = build_fact_whitelist(
        {"batch_info": batch_info, "department_summary": summary, "alerts": alerts}
    )
    report_text = (
        "# LedgerGuard v3.4 风险简报\n"
        "1. 排查区间：2026-03-10 至 2026-03-12（3 天窗口），共抽查 200 条记录。\n"
        "2. 整体洁净率 98.5%，其中 5 笔高危记录需重点复核。\n"
        "3. 合法总额 ¥7,860.00，拆单合计 ¥5,300.00（审批阈值 5000.00 元）[凭证 V2026-0140 / 第 141 行]。\n"
    )
    check = verify_report_facts(report_text, whitelist)
    assert check["passed"] is True
    assert check["issues"] == []


def test_hallucination_intercepted_and_auto_corrected() -> None:
    """场景 3：初稿篡改金额（5800）+ 编造凭证号（V2026-9999），护栏拦截并重试纠偏为 CORRECTED。"""
    batch_info, summary, alerts = _sample_context()
    fake = ScriptedFakeLLM(
        [
            # 第 1 次：故意造假
            "## 风险简报\n- 市场部拆单合计 ¥5,800.00 [凭证 V2026-9999 / 第 141 行]。",
            # 第 2 次：收到纠偏指令后改正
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
    """场景 4：连续两次输出假行号第 888 行 -> 不崩溃，返回 FLAGGED 并精确点出 888。"""
    batch_info, summary, alerts = _sample_context()
    fake = ScriptedFakeLLM(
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
    """场景 5：10 组不同形态的对抗幻觉攻击集拦截率必须达到 100%，且正常样本 0 误杀。"""
    report = evaluate_v34_guardrail()
    assert report["adversarial_total"] >= 10
    assert report["adversarial_blocked"] == report["adversarial_total"]
    assert report["interception_rate"] == 1.0
    assert report["benign_false_blocks"] == 0


def test_fastapi_report_verification_field_and_architecture_guard(tmp_path: Path) -> None:
    """场景 6：FastAPI /report 返回 verification 字段；架构红线零 import src 持续全绿。"""
    db_path = tmp_path / "v34_api.db"
    fake = ScriptedFakeLLM(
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

    # 前端架构红线与 html.escape 守卫
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content
        assert "from src" not in content


def test_executive_summary_precomputed_and_whitelisted() -> None:
    """场景 7：executive_summary 精确预计算 legal_total_amount 与去重 dedup_risk_amount 并自动入白名单。"""
    from src.reporter import _build_audit_payload

    batch_info, summary, alerts = _sample_context()
    expenses = [
        {"voucher_id": "V2026-0140", "department": "市场部", "amount": Decimal("2700.00")},
        {"voucher_id": "V2026-0145", "department": "市场部", "amount": Decimal("2600.00")},
        {"voucher_id": "V2026-0023", "department": "销售部", "amount": Decimal("1280.00")},
        {"voucher_id": "V2026-0024", "department": "销售部", "amount": Decimal("1280.00")},
    ]
    # 故意让 V2026-0140 同时命中两条规则，验证去重不重复累加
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

    # 标准四段 4C 内审报告直接引用 executive_summary 金额，一次 PASSED
    fake = ScriptedFakeLLM(
        [
            "#### 一、审计概况与依据\n本次核查覆盖 200 条报销记录，前置数据体检拦截 3 条。\n"
            "#### 二、审计综合结论\n本批次评级为高风险，合法报销总额 ¥7,860.00，去重风险敞口 ¥7,860.00（占 100.0%）。\n"
            "#### 三、主要审计发现\n- **审计事实**：拆单合计 ¥5,300.00 [凭证 V2026-0140、V2026-0145 / 第 141、146 行]。\n"
            "#### 四、分级审计整改建议\n- **1. 即时止损措施**：48 小时内暂停打款并补齐审批。"
        ]
    )
    res = generate_batch_report(batch_info, summary, alerts_dup, fake, expenses=expenses)
    assert res["verification"]["status"] == "PASSED"
    assert fake.call_count == 1


def test_memo_header_and_grouped_evidence_xss_safe() -> None:
    """场景 8：公文页眉与按规则分组证据列表均全量 html.escape() 防 XSS。"""
    from frontend.styles import render_grouped_evidence_list, render_memo_header

    evil = '<script>alert("xss")</script>'
    header_html = render_memo_header(
        batch_id=12,
        source_file=evil,
        model_name=evil,
        human_ts="2026-12-26 20:00",
        verification={"status": "PASSED", "checked_vouchers_count": 4, "checked_amounts_count": 2},
    )
    ev_html = render_grouped_evidence_list(
        [
            {"rule_name": "duplicate_claims", "summary": evil, "voucher_ids": [evil], "row_numbers": [2]},
            {"rule_name": "split_approvals_window", "summary": "跨日拆单", "voucher_ids": ["V2"], "row_numbers": [3]},
        ]
    )
    assert "LG-IA-2026-0012" in header_html
    assert "<script>" not in header_html
    assert "&lt;script&gt;" in header_html
    assert "<script>" not in ev_html
    assert "&lt;script&gt;" in ev_html
    assert ev_html.index("重复报销") < ev_html.index("跨日拆单")  # 高危排前
