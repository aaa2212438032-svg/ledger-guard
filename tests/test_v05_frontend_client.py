"""LedgerGuard v0.5 前端客户端、XSS 防护、图表与架构红线离线测试。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import plotly.graph_objects as go
import pytest

from frontend.api_client import APIClientError, LedgerGuardAPIClient
from frontend.charts import build_alert_rule_bar_chart, build_department_bar_chart
from frontend.styles import render_alert_card, render_evidence_card, render_kpi_card


def _mock_client(handler) -> LedgerGuardAPIClient:
    return LedgerGuardAPIClient(
        base_url="http://testserver",
        transport=httpx.MockTransport(handler),
    )


def test_api_client_all_five_endpoints_200() -> None:
    """场景 1：5 个接口在正常 200 响应下均可准确解析返回 JSON。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "version": "0.3.0"})
        if request.url.path == "/api/v1/audit/upload":
            return httpx.Response(
                200,
                json={
                    "batch_id": 1,
                    "source_file": "demo.csv",
                    "total_rows": 5,
                    "clean_rows": 4,
                    "dirty_rows": 1,
                    "alert_count": 2,
                    "dirty_records": [],
                    "alerts": [],
                },
            )
        if request.url.path == "/api/v1/batches/1/summary":
            return httpx.Response(
                200,
                json={
                    "batch_id": 1,
                    "departments": [
                        {
                            "department": "市场部",
                            "expense_count": 2,
                            "total_amount_cents": 530000,
                            "total_amount": "5300.00",
                        }
                    ],
                },
            )
        if request.url.path == "/api/v1/batches/1/alerts":
            return httpx.Response(200, json={"batch_id": 1, "alert_count": 0, "alerts": []})
        if request.url.path == "/api/v1/batches/1/report":
            return httpx.Response(
                200,
                json={
                    "batch_id": 1,
                    "source_file": "demo.csv",
                    "model": "fake-model",
                    "alert_count": 0,
                    "report_markdown": "本批次未检出规则异常",
                    "evidence_refs": [],
                    "generated_at": "2026-12-24T00:00:00+00:00",
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    client = _mock_client(handler)
    assert client.check_health()["status"] == "ok"
    assert client.upload_audit_csv("demo.csv", b"a,b\n1,2")["batch_id"] == 1
    assert client.get_batch_summary(1)["departments"][0]["total_amount"] == "5300.00"
    assert client.get_batch_alerts(1)["batch_id"] == 1
    assert client.generate_batch_report(1)["model"] == "fake-model"


@pytest.mark.parametrize(
    "status_code,detail_text",
    [
        (400, "仅支持上传 .csv 格式的文件"),
        (404, "未找到批次 batch_id=999"),
        (502, "调用大模型服务失败或超时"),
        (503, "尚未配置有效的 LLM_API_KEY"),
    ],
)
def test_api_client_error_status_codes_mapped(status_code: int, detail_text: str) -> None:
    """场景 2：400/404/502/503 准确映射为 APIClientError 并保留 status_code 与 detail。"""

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code,
            content=json.dumps({"detail": detail_text}, ensure_ascii=False).encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    client = _mock_client(handler)
    with pytest.raises(APIClientError) as exc_info:
        client.get_batch_summary(999)

    assert exc_info.value.status_code == status_code
    assert detail_text in exc_info.value.message


def test_api_client_connect_error_and_timeout_friendly_messages() -> None:
    """场景 3：断网 ConnectError 与 TimeoutException 返回友好中文提示。"""

    def conn_err_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(APIClientError) as conn_exc:
        _mock_client(conn_err_handler).check_health()
    assert "无法连接后端服务" in conn_exc.value.message
    assert "uvicorn" in conn_exc.value.message

    with pytest.raises(APIClientError) as timeout_exc:
        _mock_client(timeout_handler).generate_batch_report(1)
    assert "超时" in timeout_exc.value.message


def test_styles_escape_xss_payloads() -> None:
    """场景 4：所有卡片渲染器强制转义恶意 <script> 标签，防 XSS 注入。"""
    payload = '<script>alert("xss")</script>'

    kpi_html = render_kpi_card(payload, payload, payload)
    alert_html = render_alert_card(payload, "high", payload, payload, payload)
    evidence_html = render_evidence_card(payload, payload, payload, payload)

    for html_str in (kpi_html, alert_html, evidence_html):
        assert "<script>" not in html_str
        assert "&lt;script&gt;" in html_str


def test_charts_builders_return_valid_figures_for_normal_and_empty_data() -> None:
    """场景 5：图表构造器对正常数据和空列表均返回有效 Plotly Figure 且不崩溃。"""
    dept_fig = build_department_bar_chart(
        [{"department": "市场部", "expense_count": 3, "total_amount": "1500.50"}]
    )
    dept_empty = build_department_bar_chart([])
    alert_fig = build_alert_rule_bar_chart(
        [
            {"rule_name": "duplicate_claims"},
            {"rule_name": "split_approvals"},
            {"rule_name": "amount_outliers"},
        ]
    )
    alert_empty = build_alert_rule_bar_chart([])

    for fig in (dept_fig, dept_empty, alert_fig, alert_empty):
        assert isinstance(fig, go.Figure)


def test_frontend_architecture_guard_no_src_imports() -> None:
    """场景 6：架构红线守卫——frontend/ 下任何 .py 文件严禁出现 import src / from src。"""
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    py_files = sorted(frontend_dir.rglob("*.py"))
    assert py_files, "frontend/ 目录下未找到 Python 文件"

    for py_file in py_files:
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content, f"{py_file} 违反前后端分离红线：包含 import src"
        assert "from src" not in content, f"{py_file} 违反前后端分离红线：包含 from src"
