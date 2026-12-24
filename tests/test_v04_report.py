"""LedgerGuard v0.4 零费用离线自动化测试（FakeLLMClient + tmp_path 临时库）。"""

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import app, get_db_path, get_llm_client
from src.llm_client import LLMConfigError, LLMServiceError
from src.reporter import build_report_prompts


class FakeLLMClient:
    """极简假大模型客户端：记录调用次数与 Prompt，绝不发起真实外网请求。"""

    def __init__(
        self,
        response_text: str = "## 风险简报\n- 检测到疑似重复报销 [凭证 V002、V003 / 第 3、4 行]",
        error: Exception | None = None,
        model_name: str = "fake-deepseek-chat",
    ) -> None:
        self._response_text = response_text
        self._error = error
        self._model_name = model_name
        self.call_count = 0
        self.last_system_prompt: str | None = None
        self.last_user_prompt: str | None = None

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.call_count += 1
        self.last_system_prompt = system_prompt
        self.last_user_prompt = user_prompt
        if self._error is not None:
            raise self._error
        return self._response_text


def _build_dirty_csv_bytes() -> bytes:
    """构造含 1 条脏数据 + 1 组重复报销 + 1 组拆单的测试 CSV。"""
    csv_text = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V001,2026-01-10,行政部,办公用品,晨光文具,,金额缺失",
            "V002,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,出差住宿",
            "V003,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,重复报销",
            "V004,2026-02-01,市场部,办公用品,齐心办公,2600.00,拆单1",
            "V005,2026-02-01,市场部,办公用品,齐心办公,2700.00,拆单2",
        ]
    )
    return csv_text.encode("utf-8-sig")


def _build_clean_csv_bytes() -> bytes:
    """构造完全正常、无任何异常告警的测试 CSV。"""
    csv_text = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V101,2026-01-05,研发部,云与软件服务,阿里云计算,500.00,测试环境月费",
            "V102,2026-01-06,行政部,办公用品,得力办公,120.00,打印纸采购",
        ]
    )
    return csv_text.encode("utf-8-sig")


def _make_client(tmp_path: Path, fake_llm: FakeLLMClient):
    """创建隔离临时库与 FakeLLMClient 的 TestClient 上下文辅助。"""
    test_db = tmp_path / "report_test.db"
    app.dependency_overrides[get_db_path] = lambda: test_db
    app.dependency_overrides[get_llm_client] = lambda: fake_llm
    return TestClient(app)


def test_build_report_prompts_contains_rules_and_exact_evidence() -> None:
    """场景 1：纯函数 Prompt 组装包含防重算与行号溯源规则，并准确写入真实证据。"""
    batch_info = {
        "id": 7,
        "source_file": "sample.csv",
        "imported_at": "2026-12-24T00:00:00+00:00",
        "total_rows": 10,
        "clean_rows": 9,
        "dirty_rows": 1,
    }
    summary = [
        {
            "department": "市场部",
            "expense_count": 2,
            "total_amount_cents": 530000,
            "total_amount": Decimal("5300.00"),
        }
    ]
    alerts = [
        {
            "rule_name": "split_approvals",
            "summary": "2026-02-01 市场部 齐心办公 2 笔合计 5300.00",
            "details": {
                "total_amount": Decimal("5300.00"),
                "voucher_ids": ["V004", "V005"],
                "row_numbers": [5, 6],
            },
        }
    ]

    system_prompt, user_prompt = build_report_prompts(batch_info, summary, alerts)

    assert "严禁重新计算" in system_prompt
    assert "凭证号" in system_prompt and "原始行号" in system_prompt
    assert "本批次未检出规则异常" in system_prompt
    assert "5300.00" in user_prompt
    assert "V004" in user_prompt and "V005" in user_prompt
    assert "5" in user_prompt and "6" in user_prompt


def test_generate_report_success_200(tmp_path: Path) -> None:
    """场景 2：带雷 CSV 生成报告返回 200，evidence_refs 准确且只调用 1 次假模型。"""
    fake_llm = FakeLLMClient()
    client = _make_client(tmp_path, fake_llm)
    try:
        upload_resp = client.post(
            "/api/v1/audit/upload",
            files={"file": ("dirty.csv", _build_dirty_csv_bytes(), "text/csv")},
        )
        assert upload_resp.status_code == 200
        batch_id = upload_resp.json()["batch_id"]

        report_resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert report_resp.status_code == 200
        body = report_resp.json()

        assert body["batch_id"] == batch_id
        assert body["source_file"] == "dirty.csv"
        assert body["model"] == "fake-deepseek-chat"
        assert body["alert_count"] == 2
        assert "风险简报" in body["report_markdown"]
        assert len(body["evidence_refs"]) == 2
        assert fake_llm.call_count == 1
        assert body["evidence_refs"][0]["voucher_ids"] == ["V002", "V003"]
        assert body["evidence_refs"][0]["row_numbers"] == [3, 4]
        assert body["evidence_refs"][1]["voucher_ids"] == ["V004", "V005"]
        assert body["evidence_refs"][1]["row_numbers"] == [5, 6]
    finally:
        app.dependency_overrides.clear()


def test_generate_report_clean_batch_200(tmp_path: Path) -> None:
    """场景 3：无异常干净账单生成报告返回 200，alert_count=0 且 evidence_refs=[]。"""
    fake_llm = FakeLLMClient(response_text="本批次未检出规则异常")
    client = _make_client(tmp_path, fake_llm)
    try:
        upload_resp = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        )
        assert upload_resp.status_code == 200
        batch_id = upload_resp.json()["batch_id"]

        report_resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert report_resp.status_code == 200
        body = report_resp.json()

        assert body["alert_count"] == 0
        assert body["evidence_refs"] == []
        assert body["report_markdown"] == "本批次未检出规则异常"
        assert fake_llm.call_count == 1
    finally:
        app.dependency_overrides.clear()


def test_generate_report_nonexistent_batch_404_no_llm_call(tmp_path: Path) -> None:
    """场景 4：不存在的 batch_id 先返回 404，假模型调用次数为 0（零 Token 浪费）。"""
    fake_llm = FakeLLMClient()
    client = _make_client(tmp_path, fake_llm)
    try:
        resp = client.post("/api/v1/batches/999999/report")
        assert resp.status_code == 404
        assert fake_llm.call_count == 0
    finally:
        app.dependency_overrides.clear()


def test_generate_report_missing_api_key_returns_503(tmp_path: Path) -> None:
    """场景 5：缺少 API Key（LLMConfigError）时礼貌返回 503。"""
    fake_llm = FakeLLMClient(error=LLMConfigError("尚未配置有效的 LLM_API_KEY"))
    client = _make_client(tmp_path, fake_llm)
    try:
        upload_resp = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        )
        batch_id = upload_resp.json()["batch_id"]

        resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert resp.status_code == 503
        assert "LLM_API_KEY" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_generate_report_upstream_error_returns_502(tmp_path: Path) -> None:
    """场景 6：上游大模型超时/失败（LLMServiceError）时优雅返回 502。"""
    fake_llm = FakeLLMClient(error=LLMServiceError("调用大模型服务失败或超时"))
    client = _make_client(tmp_path, fake_llm)
    try:
        upload_resp = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        )
        batch_id = upload_resp.json()["batch_id"]

        resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert resp.status_code == 502
        assert "失败或超时" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()
