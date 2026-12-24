"""LedgerGuard v0.3 FastAPI 接口自动化测试（使用 tmp_path 临时库隔离）。"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.api import app, get_db_path


@pytest.fixture()
def client(tmp_path: Path):
    """提供使用临时 SQLite 数据库的 TestClient，绝不污染真实数据库。"""
    test_db_path = tmp_path / "api_test.db"

    def _override_db_path() -> Path:
        return test_db_path

    app.dependency_overrides[get_db_path] = _override_db_path
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def _build_sample_csv_bytes() -> bytes:
    """构造内存测试 CSV：含 1 条脏数据 + 1 组重复报销 + 1 组拆单。"""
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


def test_health_check_ok(client: TestClient) -> None:
    """场景 1：GET /health 返回 200 及预期状态与版本号。"""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.3.0"}


def test_upload_valid_csv_returns_accurate_audit_result(client: TestClient) -> None:
    """场景 2：上传含脏数据与异常的合法 CSV，返回 200 且计数和告警准确。"""
    csv_bytes = _build_sample_csv_bytes()
    response = client.post(
        "/api/v1/audit/upload",
        files={"file": ("test_ledger.csv", csv_bytes, "text/csv")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["batch_id"] >= 1
    assert body["source_file"] == "test_ledger.csv"
    assert body["total_rows"] == 5
    assert body["clean_rows"] == 4
    assert body["dirty_rows"] == 1
    assert body["alert_count"] == 2  # 1 组重复报销 + 1 组拆单（单类不足 4 条，IQR 跳过）
    assert body["dirty_records"][0]["voucher_id"] == "V001"
    rule_names = sorted(a["rule_name"] for a in body["alerts"])
    assert rule_names == ["duplicate_claims", "split_approvals"]


def test_upload_invalid_file_or_empty_csv_returns_400(client: TestClient) -> None:
    """场景 3：上传非 CSV 文件或空 CSV 文件均准确返回 400。"""
    txt_resp = client.post(
        "/api/v1/audit/upload",
        files={"file": ("test.txt", b"hello world", "text/plain")},
    )
    assert txt_resp.status_code == 400

    empty_resp = client.post(
        "/api/v1/audit/upload",
        files={"file": ("empty.csv", b"   \n", "text/csv")},
    )
    assert empty_resp.status_code == 400


def test_get_batch_alerts_and_summary_match_uploaded_data(client: TestClient) -> None:
    """场景 4：用上传拿到的 batch_id 查询 /alerts 和 /summary，返回 200 且数据一致。"""
    upload_resp = client.post(
        "/api/v1/audit/upload",
        files={"file": ("batch_check.csv", _build_sample_csv_bytes(), "text/csv")},
    )
    assert upload_resp.status_code == 200
    batch_id = upload_resp.json()["batch_id"]

    alerts_resp = client.get(f"/api/v1/batches/{batch_id}/alerts")
    assert alerts_resp.status_code == 200
    alerts_body = alerts_resp.json()
    assert alerts_body["batch_id"] == batch_id
    assert alerts_body["alert_count"] == 2
    assert len(alerts_body["alerts"]) == 2

    summary_resp = client.get(f"/api/v1/batches/{batch_id}/summary")
    assert summary_resp.status_code == 200
    summary_body = summary_resp.json()
    assert summary_body["batch_id"] == batch_id
    assert summary_body["departments"] == [
        {
            "department": "市场部",
            "expense_count": 2,
            "total_amount_cents": 530000,
            "total_amount": "5300.00",
        },
        {
            "department": "销售部",
            "expense_count": 2,
            "total_amount_cents": 256000,
            "total_amount": "2560.00",
        },
    ]


def test_nonexistent_batch_returns_404(client: TestClient) -> None:
    """场景 5：查询不存在的 batch_id 时 /alerts 和 /summary 均返回 404。"""
    alerts_resp = client.get("/api/v1/batches/999999/alerts")
    assert alerts_resp.status_code == 404

    summary_resp = client.get("/api/v1/batches/999999/summary")
    assert summary_resp.status_code == 404
