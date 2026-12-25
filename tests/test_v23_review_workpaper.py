"""v2.3 告警人工复核留痕 + 多页签 Excel 审计底稿导出离线自动化测试。

严格隔离真实 data/ledger_guard.db，使用 tmp_path 与 httpx.MockTransport。
"""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import httpx
import openpyxl
import pytest
from fastapi.testclient import TestClient

from frontend.api_client import APIClientError, LedgerGuardAPIClient
from frontend.styles import render_alert_card
from src.api import app, get_db_path
from src.storage import get_batch_alerts, init_db


def test_legacy_db_non_destructive_migration(tmp_path: Path) -> None:
    """场景 1：老库无损迁移——旧版 audit_alerts 表缺少 4 个复核字段时，init_db 自动补齐且老数据完好无损。"""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE import_batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_file TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    total_rows INTEGER NOT NULL,
                    clean_rows INTEGER NOT NULL,
                    dirty_rows INTEGER NOT NULL
                );
                CREATE TABLE audit_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    rule_name TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );
                """
            )
            conn.execute(
                """
                INSERT INTO import_batches (source_file, imported_at, total_rows, clean_rows, dirty_rows)
                VALUES ('old.csv', '2026-01-01T00:00:00+00:00', 10, 10, 0)
                """
            )
            conn.execute(
                """
                INSERT INTO audit_alerts (batch_id, rule_name, summary, details_json, created_at)
                VALUES (1, 'duplicate_claims', '老库历史重复告警', '{"voucher_ids": ["V001", "V002"]}', '2026-01-01T00:00:00+00:00')
                """
            )
    finally:
        conn.close()

    # 运行增量迁移（并验证重复调用幂等）
    init_db(db_path)
    init_db(db_path)

    alerts = get_batch_alerts(db_path, 1)
    assert len(alerts) == 1
    assert alerts[0]["summary"] == "老库历史重复告警"
    assert alerts[0]["review_status"] == "PENDING"
    assert alerts[0]["reviewer"] == ""
    assert alerts[0]["review_comment"] == ""
    assert alerts[0]["reviewed_at"] == ""


def _upload_sample_batch(client: TestClient) -> tuple[int, list[dict]]:
    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V501,2026-01-10,销售部,差旅住宿,携程商旅,1200.00,出差住宿",
            "V502,2026-01-10,销售部,差旅住宿,携程商旅,1200.00,重复报销",
            "V503,2026-01-12,行政部,办公用品,得力办公,350.00,无票补登文具",
        ]
    ).encode("utf-8-sig")
    resp = client.post(
        "/api/v1/audit/upload",
        params={"enable_keyword_rules": "true"},
        files={"file": ("sample_v23.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200
    body = resp.json()
    return body["batch_id"], body["alerts"]


def test_patch_alert_review_persistence_and_timestamps(tmp_path: Path) -> None:
    """场景 2：PATCH 复核接口将告警更新为 CONFIRMED 与 FALSE_POSITIVE，二次查询确认持久化与时间戳。"""
    db_path = tmp_path / "review.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        batch_id, alerts = _upload_sample_batch(client)
        assert len(alerts) >= 2

        id_1 = alerts[0]["id"]
        id_2 = alerts[1]["id"]

        r1 = client.patch(
            f"/api/v1/alerts/{id_1}/review",
            json={
                "review_status": "CONFIRMED",
                "reviewer": "王审计",
                "review_comment": "已核对原始凭证确认重复报销",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["review_status"] == "CONFIRMED"
        assert d1["reviewer"] == "王审计"
        assert d1["review_comment"] == "已核对原始凭证确认重复报销"
        assert d1["reviewed_at"] != ""

        r2 = client.patch(
            f"/api/v1/alerts/{id_2}/review",
            json={
                "review_status": "FALSE_POSITIVE",
                "reviewer": "李复核",
                "review_comment": "事后已补交纸质发票",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["review_status"] == "FALSE_POSITIVE"

        # 二次 GET 查询验证持久化生效
        check = client.get(f"/api/v1/batches/{batch_id}/alerts")
        assert check.status_code == 200
        by_id = {a["id"]: a for a in check.json()["alerts"]}
        assert by_id[id_1]["review_status"] == "CONFIRMED"
        assert by_id[id_1]["reviewer"] == "王审计"
        assert by_id[id_1]["reviewed_at"] != ""
        assert by_id[id_2]["review_status"] == "FALSE_POSITIVE"
        assert by_id[id_2]["reviewer"] == "李复核"
    finally:
        app.dependency_overrides.clear()


def test_patch_alert_review_invalid_status_and_404(tmp_path: Path) -> None:
    """场景 3：非法复核状态返回 400/422，不存在的 alert_id 返回 404。"""
    db_path = tmp_path / "review_err.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        _, alerts = _upload_sample_batch(client)
        valid_id = alerts[0]["id"]

        bad_status = client.patch(
            f"/api/v1/alerts/{valid_id}/review",
            json={"review_status": "INVALID_STATE", "reviewer": "张三", "review_comment": ""},
        )
        assert bad_status.status_code in (400, 422)

        missing = client.patch(
            "/api/v1/alerts/999999/review",
            json={"review_status": "CONFIRMED", "reviewer": "张三", "review_comment": ""},
        )
        assert missing.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_workpaper_excel_export_before_and_after_reconciliation(tmp_path: Path) -> None:
    """场景 4：导出 4 页签 Excel 底稿（未对账 & 已对账两种状态）并用 openpyxl 真实打开核验内容。"""
    db_path = tmp_path / "workpaper.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        batch_id, alerts = _upload_sample_batch(client)
        alert_id = alerts[0]["id"]

        # 先做一条人工复核留痕
        client.patch(
            f"/api/v1/alerts/{alert_id}/review",
            json={
                "review_status": "CONFIRMED",
                "reviewer": "陈内审",
                "review_comment": "确认需追回重复款项",
            },
        )

        # 1) 未执行银企对账时导出
        resp_no_recon = client.get(f"/api/v1/batches/{batch_id}/workpaper")
        assert resp_no_recon.status_code == 200
        assert "spreadsheetml.sheet" in resp_no_recon.headers["content-type"]
        assert f"ledger_guard_batch_{batch_id}_workpaper.xlsx" in resp_no_recon.headers["content-disposition"]

        wb1 = openpyxl.load_workbook(io.BytesIO(resp_no_recon.content))
        assert wb1.sheetnames == [
            "审计结论汇总",
            "风险告警及复核明细",
            "银企对账差异明细",
            "各部门费用汇总",
        ]
        summary_values_1 = [row[1] for row in wb1["审计结论汇总"].iter_rows(min_row=2, values_only=True)]
        assert "未执行银企对账" in summary_values_1
        assert 2750.0 in summary_values_1  # 1200 + 1200 + 350

        alert_rows_1 = list(wb1["风险告警及复核明细"].iter_rows(min_row=2, values_only=True))
        assert any(r[6] == "确认异常" and r[7] == "陈内审" and r[8] == "确认需追回重复款项" for r in alert_rows_1)

        recon_rows_1 = list(wb1["银企对账差异明细"].iter_rows(min_row=2, values_only=True))
        assert "尚未执行银企对账" in str(recon_rows_1[0][8])

        # 2) 上传银行对账单后再导出（1 笔匹配、1 笔有账无银、1 笔有银无账）
        bank_csv = "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "B501,2026-01-10,携程商旅,1200.00,V501,正常付款",
                "B503,2026-01-12,得力办公,350.00,V503,正常付款",
                "B599,2026-01-20,未知私户,888.00,,疑似账外转款",
            ]
        ).encode("utf-8-sig")
        rec_resp = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        )
        assert rec_resp.status_code == 200

        resp_with_recon = client.get(f"/api/v1/batches/{batch_id}/workpaper")
        assert resp_with_recon.status_code == 200
        wb2 = openpyxl.load_workbook(io.BytesIO(resp_with_recon.content))
        recon_rows_2 = list(wb2["银企对账差异明细"].iter_rows(min_row=2, values_only=True))
        statuses = {r[0] for r in recon_rows_2}
        assert "有账无银" in statuses
        assert "有银无账" in statuses
        assert "完全勾稽" not in statuses  # 仅列差异项
    finally:
        app.dependency_overrides.clear()


def test_workpaper_nonexistent_batch_returns_404(tmp_path: Path) -> None:
    """场景 5：请求不存在批次的 /workpaper 返回 404。"""
    db_path = tmp_path / "wp_404.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        resp = client.get("/api/v1/batches/999999/workpaper")
        assert resp.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_frontend_client_review_and_workpaper_mock_transport() -> None:
    """场景 6：前端 LedgerGuardAPIClient 的 update_alert_review 与 download_batch_workpaper 离线测试。"""
    captured: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, request.url.path))
        if request.method == "PATCH" and request.url.path == "/api/v1/alerts/7/review":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                content=json.dumps(
                    {
                        "id": 7,
                        "batch_id": 1,
                        "rule_name": "duplicate_claims",
                        "summary": "测试",
                        "details": {},
                        "created_at": "2026-01-01T00:00:00+00:00",
                        "review_status": body["review_status"],
                        "reviewer": body["reviewer"],
                        "review_comment": body["review_comment"],
                        "reviewed_at": "2026-01-02T00:00:00+00:00",
                    }
                ).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
        if request.method == "GET" and request.url.path == "/api/v1/batches/1/workpaper":
            return httpx.Response(
                200,
                content=b"PK\x03\x04fake-xlsx-bytes",
                headers={
                    "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                },
            )
        return httpx.Response(
            404,
            content=json.dumps({"detail": "未找到批次"}).encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    api = LedgerGuardAPIClient(base_url="http://mock.local", transport=httpx.MockTransport(handler))
    updated = api.update_alert_review(7, "CONFIRMED", "张审计", "核实属实")
    assert updated["review_status"] == "CONFIRMED"
    assert updated["reviewer"] == "张审计"

    xlsx_bytes = api.download_batch_workpaper(1)
    assert xlsx_bytes.startswith(b"PK\x03\x04")
    assert ("PATCH", "/api/v1/alerts/7/review") in captured
    assert ("GET", "/api/v1/batches/1/workpaper") in captured

    with pytest.raises(APIClientError) as exc_info:
        api.download_batch_workpaper(999)
    assert exc_info.value.status_code == 404


def test_review_fields_xss_escaped() -> None:
    """场景 7：复核人与复核备注传入恶意 <script> 标签时被 html.escape() 安全转义。"""
    rendered = render_alert_card(
        rule_label="重复报销",
        severity="high",
        summary="正常摘要",
        vouchers_text="V001",
        rows_text="第2行",
        amount_text="¥100.00",
        review_status="CONFIRMED",
        reviewer='<script>alert("r")</script>',
        review_comment='<script>alert(1)</script>',
        reviewed_at="2026-01-02T00:00:00+00:00",
    )
    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(&quot;r&quot;)&lt;/script&gt;" in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered


def test_v23_architecture_guard_no_src_imports() -> None:
    """场景 8：源码级零 import src 架构守卫持续全绿。"""
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content, f"{py_file.name} 违反前后端分离红线"
        assert "from src" not in content, f"{py_file.name} 违反前后端分离红线"
