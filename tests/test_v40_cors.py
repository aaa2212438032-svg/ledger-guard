"""v4.0 CORS 中间件验证测试（确保本地 Vite 前端可正常跨域调用）。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.api import app


def test_cors_allows_local_vite_origin() -> None:
    """验证 http://localhost:5173 的预检与 GET 请求均返回正确的 CORS 响应头。"""
    client = TestClient(app)

    preflight = client.options(
        "/api/v1/batches",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"

    resp = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
