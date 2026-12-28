"""FastAPI 核心契约、CORS 策略、参数校验与模块化路由架构守卫测试套件。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src import APP_VERSION
from src.api import app, get_db_path


@pytest.fixture()
def client(tmp_path: Path):
    """提供使用临时 SQLite 数据库的 TestClient，绝不污染真实数据库。"""
    test_db_path = tmp_path / "api_test.db"
    app.dependency_overrides[get_db_path] = lambda: test_db_path
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def _build_sample_csv_bytes() -> bytes:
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
    """GET /health 返回 200 及与 src.APP_VERSION 一致的版本号。"""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": APP_VERSION}
    assert APP_VERSION == "5.0.0"


def test_upload_valid_csv_returns_accurate_audit_result(client: TestClient) -> None:
    """上传含异常与剔除行的合法 CSV，返回 200 且计数和告警准确。"""
    response = client.post(
        "/api/v1/audit/upload",
        files={"file": ("test_ledger.csv", _build_sample_csv_bytes(), "text/csv")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["batch_id"] >= 1
    assert body["source_file"] == "test_ledger.csv"
    assert body["total_rows"] == 5
    assert body["clean_rows"] == 4
    assert body["dirty_rows"] == 1
    assert body["alert_count"] == 2
    assert body["dirty_records"][0]["voucher_id"] == "V001"
    assert sorted(a["rule_name"] for a in body["alerts"]) == ["duplicate_claims", "split_approvals"]


def test_upload_invalid_file_or_empty_csv_returns_400(client: TestClient) -> None:
    """上传非法扩展名或空 CSV 文件均返回 400。"""
    assert (
        client.post(
            "/api/v1/audit/upload",
            files={"file": ("test.txt", b"hello world", "text/plain")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/audit/upload",
            files={"file": ("empty.csv", b"   \n", "text/csv")},
        ).status_code
        == 400
    )


def test_get_batch_alerts_and_summary_match_uploaded_data(client: TestClient) -> None:
    """用上传拿到的 batch_id 查询 /alerts 和 /summary，返回 200 且数据一致。"""
    upload_resp = client.post(
        "/api/v1/audit/upload",
        files={"file": ("batch_check.csv", _build_sample_csv_bytes(), "text/csv")},
    )
    batch_id = upload_resp.json()["batch_id"]

    alerts_resp = client.get(f"/api/v1/batches/{batch_id}/alerts")
    assert alerts_resp.status_code == 200
    assert alerts_resp.json()["alert_count"] == 2

    summary_resp = client.get(f"/api/v1/batches/{batch_id}/summary")
    assert summary_resp.status_code == 200
    assert summary_resp.json()["departments"] == [
        {"department": "市场部", "expense_count": 2, "total_amount_cents": 530000, "total_amount": "5300.00"},
        {"department": "销售部", "expense_count": 2, "total_amount_cents": 256000, "total_amount": "2560.00"},
    ]


def test_nonexistent_batch_returns_404(client: TestClient) -> None:
    """查询不存在的 batch_id 时 /alerts 和 /summary 均返回 404。"""
    assert client.get("/api/v1/batches/999999/alerts").status_code == 404
    assert client.get("/api/v1/batches/999999/summary").status_code == 404


def test_api_upload_with_advanced_params_and_validation_400(client: TestClient) -> None:
    """FastAPI 进阶规则参数生效，非法参数返回 400。"""
    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V401,2026-03-10,销售部,差旅住宿,华住集团,2600.00,出差住宿1",
            "V402,2026-03-12,销售部,差旅住宿,华住集团,2700.00,无票补登",
            "V403,2026-01-31,市场部,团队餐饮,外婆家餐饮,3800.00,周末月末聚餐",
        ]
    ).encode("utf-8-sig")

    resp = client.post(
        "/api/v1/audit/upload",
        params={
            "split_window_days": 3,
            "materiality_threshold": "500",
            "enable_timing_rules": True,
            "enable_keyword_rules": True,
        },
        files={"file": ("adv.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200
    rule_names = {a["rule_name"] for a in resp.json()["alerts"]}
    assert {"split_approvals_window", "timing_anomalies", "keyword_red_flags"}.issubset(rule_names)

    assert (
        client.post(
            "/api/v1/audit/upload",
            params={"split_window_days": 0},
            files={"file": ("adv.csv", csv_bytes, "text/csv")},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/audit/upload",
            params={"materiality_threshold": "-10"},
            files={"file": ("adv.csv", csv_bytes, "text/csv")},
        ).status_code
        == 400
    )


def test_api_get_batch_expenses_200_and_404(client: TestClient) -> None:
    """GET /api/v1/batches/{batch_id}/expenses 返回 200 合法流水与 404 不存在批次。"""
    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V501,2026-01-05,行政部,办公用品,得力办公,120.00,日常文具",
            "V502,2026-01-06,销售部,差旅住宿,携程商旅,880.50,出差住宿",
            "V503,2026-01-07,财务部,办公用品,晨光文具,,缺失金额",
        ]
    ).encode("utf-8-sig")
    batch_id = client.post(
        "/api/v1/audit/upload",
        files={"file": ("exp.csv", csv_bytes, "text/csv")},
    ).json()["batch_id"]

    resp_200 = client.get(f"/api/v1/batches/{batch_id}/expenses")
    assert resp_200.status_code == 200
    body = resp_200.json()
    assert body["expense_count"] == 2
    assert body["expenses"][0]["voucher_id"] == "V501"
    assert body["expenses"][1]["amount"] == "880.50"
    assert client.get("/api/v1/batches/999999/expenses").status_code == 404


def test_api_precision_params_200_and_invalid_method_400(client: TestClient) -> None:
    """模糊往来单位与 log_iqr 参数生效，非法 outlier_method 返回 400。"""
    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "VA1,2026-01-10,销售部,差旅住宿,星河商旅,1280.00,住宿",
            "VA2,2026-01-11,销售部,差旅住宿,星河旅行网（上海）有限公司,1280.00,住宿",
        ]
    ).encode("utf-8-sig")

    assert (
        client.post(
            "/api/v1/audit/upload",
            params={"outlier_method": "invalid_algo"},
            files={"file": ("t.csv", csv_bytes, "text/csv")},
        ).status_code
        == 400
    )

    ok = client.post(
        "/api/v1/audit/upload",
        params={
            "enable_fuzzy_vendor": "true",
            "duplicate_date_tolerance": 1,
            "outlier_method": "log_iqr",
            "min_group_size": 10,
        },
        files={"file": ("t.csv", csv_bytes, "text/csv")},
    )
    assert ok.status_code == 200
    assert ok.json()["alert_count"] == 1


def test_cors_allows_local_vite_origin() -> None:
    """http://localhost:5173 的预检与 GET 请求均返回正确的 CORS 响应头。"""
    client = TestClient(app)
    preflight = client.options(
        "/api/v1/batches",
        headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"},
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"

    resp = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_cors_preflight_allows_put_for_category_thresholds(client: TestClient) -> None:
    """OPTIONS 预检请求放行 PUT 方法，确保保存分科目审批线不被浏览器跨域拦截。"""
    resp = client.options(
        "/api/v1/rules/category-thresholds",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert resp.status_code == 200
    allow_methods = resp.headers.get("access-control-allow-methods", "")
    assert "PUT" in [m.strip().upper() for m in allow_methods.split(",")]


def test_api_modular_architecture_and_routes_registered() -> None:
    """验证 src/api.py 已瘦身为薄装配层，全部 6 大领域路由器均已注册且核心路径可用。"""
    root = Path(__file__).resolve().parent.parent
    api_lines = (root / "src" / "api.py").read_text(encoding="utf-8").splitlines()
    assert len(api_lines) < 150, f"src/api.py 应保持薄装配层，当前 {len(api_lines)} 行"

    routers_dir = root / "src" / "routers"
    expected_routers = {"system.py", "ingest.py", "batches.py", "reconcile.py", "reports.py", "rules_config.py"}
    actual_routers = {p.name for p in routers_dir.glob("*.py") if p.name != "__init__.py"}
    assert expected_routers == actual_routers

    registered_paths = set(app.openapi()["paths"].keys())
    for required in (
        "/health",
        "/api/v1/audit/upload",
        "/api/v1/ingest/inspect",
        "/api/v1/batches",
        "/api/v1/batches/{batch_id}/reconcile",
        "/api/v1/batches/{batch_id}/report",
        "/api/v1/batches/{batch_id}/workpaper",
        "/api/v1/rules/category-thresholds",
    ):
        assert required in registered_paths
