"""v2.2 银企对账引擎全链路离线自动化测试（pytest + tmp_path + MockTransport）。

严格隔离真实 data/ledger_guard.db，不发起任何真实外网或本地端口请求。
"""

from __future__ import annotations

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from frontend.api_client import APIClientError, LedgerGuardAPIClient
from frontend.styles import render_kpi_card
from src.api import app, get_db_path
from src.reconciler import parse_bank_statements_csv, reconcile_ledger_and_bank
from src.storage import (
    get_bank_reconciliation,
    get_batch_expenses,
    get_connection,
    init_db,
    save_audit_run,
    save_bank_reconciliation,
)


def _make_expense(
    voucher_id: str,
    expense_date: str,
    vendor: str,
    amount: str,
    row_number: int = 2,
    department: str = "销售部",
    expense_id: int | None = None,
) -> dict:
    dec = Decimal(amount)
    rec = {
        "row_number": row_number,
        "voucher_id": voucher_id,
        "expense_date": expense_date,
        "department": department,
        "category": "差旅住宿",
        "vendor": vendor,
        "amount": dec,
        "amount_cents": int(dec * 100),
        "note": "测试报销",
    }
    if expense_id is not None:
        rec["id"] = expense_id
    return rec


def _make_bank_tx(
    bank_tx_id: str,
    tx_date: str,
    counterparty: str,
    amount: str,
    ref_voucher_id: str = "",
    row_number: int = 2,
) -> dict:
    dec = Decimal(amount)
    return {
        "row_number": row_number,
        "bank_tx_id": bank_tx_id,
        "tx_date": tx_date,
        "counterparty": counterparty,
        "amount": dec,
        "amount_cents": int(dec * 100),
        "ref_voucher_id": ref_voucher_id,
        "memo": "测试银行流水",
    }


def test_exact_voucher_match_and_amount_mismatch_to_cents() -> None:
    """场景 1：凭证号精准匹配（MATCHED）与金额不符（AMOUNT_MISMATCH）精确到分。"""
    expenses = [
        _make_expense("V001", "2026-01-10", "携程商旅", "1280.50", row_number=2),
        _make_expense("V002", "2026-01-11", "海底捞餐饮", "500.00", row_number=3),
    ]
    bank_txs = [
        _make_bank_tx("B001", "2026-01-10", "携程商旅", "1280.50", ref_voucher_id="V001", row_number=2),
        _make_bank_tx("B002", "2026-01-12", "海底捞餐饮", "585.55", ref_voucher_id="V002", row_number=3),
    ]

    result = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    summary = result["summary"]
    items_by_vid = {it["voucher_id"]: it for it in result["items"]}

    assert summary["matched_count"] == 1
    assert summary["mismatch_count"] == 1
    assert summary["is_balanced"] is True
    assert items_by_vid["V001"]["match_status"] == "MATCHED"
    assert items_by_vid["V001"]["diff_cents"] == 0
    assert items_by_vid["V002"]["match_status"] == "AMOUNT_MISMATCH"
    assert items_by_vid["V002"]["diff_cents"] == -8555
    assert items_by_vid["V002"]["diff_amount"] == Decimal("-85.55")


def test_settlement_delay_tolerance_days() -> None:
    """场景 2：T+2 清算延迟在 date_tolerance_days=3 下匹配成功，在 1 下不匹配。"""
    expenses = [_make_expense("V010", "2026-02-10", "阿里云计算", "1560.00")]
    bank_txs = [_make_bank_tx("B010", "2026-02-12", "阿里云计算", "1560.00", ref_voucher_id="")]

    res_ok = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    assert res_ok["summary"]["matched_count"] == 1
    assert res_ok["summary"]["book_only_count"] == 0
    assert res_ok["summary"]["bank_only_count"] == 0

    res_strict = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=1)
    assert res_strict["summary"]["matched_count"] == 0
    assert res_strict["summary"]["book_only_count"] == 1
    assert res_strict["summary"]["bank_only_count"] == 1
    assert res_strict["summary"]["is_balanced"] is True


def test_one_to_one_duplicate_claim_defense() -> None:
    """场景 3：1 对 1 核销防线——2 笔重复报销面对 1 笔银行付款，仅匹配 1 笔，另 1 笔必落入 BOOK_ONLY。"""
    expenses = [
        _make_expense("V-DUP-1", "2026-03-01", "顺丰速运", "200.00", row_number=2),
        _make_expense("V-DUP-2", "2026-03-01", "顺丰速运", "200.00", row_number=3),
    ]
    bank_txs = [
        _make_bank_tx("B-ONLY-1", "2026-03-02", "顺丰速运", "200.00", ref_voucher_id="", row_number=2),
    ]

    result = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    summary = result["summary"]

    assert summary["matched_count"] == 1
    assert summary["book_only_count"] == 1
    assert summary["book_only_amount"] == Decimal("200.00")
    assert summary["bank_only_count"] == 0
    assert summary["is_balanced"] is True


def test_bank_only_and_accounting_identity(tmp_path: Path) -> None:
    """场景 4：有银无账（BANK_ONLY）检出、银行 CSV 脏行容错隔离及恒等式校验。"""
    bank_csv = tmp_path / "bank.csv"
    bank_csv.write_text(
        "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "B100,2026-01-15,得力办公,300.00,V100,正常付款",
                "B101,2026-01-20,未知私户,4500.00,,疑似账外转款",
                "B102,2026-01-21,异常行,-50.00,,负数脏行",
            ]
        ),
        encoding="utf-8-sig",
    )
    clean_bank, dirty_bank = parse_bank_statements_csv(bank_csv)
    assert len(clean_bank) == 2
    assert len(dirty_bank) == 1

    expenses = [_make_expense("V100", "2026-01-15", "得力办公", "300.00")]
    result = reconcile_ledger_and_bank(expenses, clean_bank, date_tolerance_days=3)
    summary = result["summary"]

    assert summary["matched_count"] == 1
    assert summary["bank_only_count"] == 1
    assert summary["bank_only_amount"] == Decimal("4500.00")
    assert summary["book_total"] == Decimal("300.00")
    assert summary["bank_total"] == Decimal("4800.00")
    assert summary["net_diff"] == Decimal("-4500.00")
    assert summary["is_balanced"] is True


def test_sqlite_fk_left_join_and_idempotent_rerun(tmp_path: Path) -> None:
    """场景 5：SQLite 落库、外键约束、原生 LEFT JOIN 还原与同批次幂等覆盖重跑。"""
    db_path = tmp_path / "recon_test.db"
    init_db(db_path)

    # 1) 外键约束校验：向 bank_statements 插入不存在的 batch_id 必须触发 IntegrityError
    conn = get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO bank_statements (
                    batch_id, row_number, bank_tx_id, tx_date,
                    counterparty, amount_cents, ref_voucher_id, memo, uploaded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (99999, 2, "B-BAD", "2026-01-01", "测试", 1000, "", "", "2026-01-01T00:00:00+00:00"),
            )
    finally:
        conn.close()

    # 2) 先写入合法批次与流水
    clean_expenses = [
        _make_expense("V201", "2026-01-10", "得力办公", "199.99", row_number=2, department="行政部"),
        _make_expense("V202", "2026-01-11", "顺丰速运", "88.00", row_number=3, department="运营部"),
    ]
    batch_id = save_audit_run(db_path, "test.csv", clean_expenses, [], [])
    db_expenses = get_batch_expenses(db_path, batch_id)
    assert len(db_expenses) == 2
    assert all("id" in row for row in db_expenses)

    # 3) 对账落库并通过 LEFT JOIN 查询
    bank_txs = [
        _make_bank_tx("B201", "2026-01-10", "得力办公", "199.99", ref_voucher_id="V201", row_number=2),
        _make_bank_tx("B202", "2026-01-15", "招行手续费", "15.00", ref_voucher_id="", row_number=3),
    ]
    recon = reconcile_ledger_and_bank(db_expenses, bank_txs, date_tolerance_days=3)
    save_bank_reconciliation(db_path, batch_id, bank_txs, recon["items"])

    loaded = get_bank_reconciliation(db_path, batch_id)
    assert loaded is not None
    assert loaded["summary"]["book_total"] == Decimal("287.99")
    assert loaded["summary"]["bank_total"] == Decimal("214.99")
    assert loaded["summary"]["matched_count"] == 1
    assert loaded["summary"]["book_only_count"] == 1
    assert loaded["summary"]["bank_only_count"] == 1
    assert loaded["summary"]["is_balanced"] is True
    assert len(loaded["items"]) == 3

    # 4) 同一批次重复对账应幂等覆盖，绝不翻倍
    save_bank_reconciliation(db_path, batch_id, bank_txs, recon["items"])
    loaded_again = get_bank_reconciliation(db_path, batch_id)
    assert loaded_again is not None
    assert len(loaded_again["items"]) == 3


def test_fastapi_reconciliation_endpoints(tmp_path: Path) -> None:
    """场景 6：FastAPI 对账上传（200）、查询（200）、非法参数/文件（400）与 404 防御。"""
    db_path = tmp_path / "api_recon.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        # 上传一份报销流水创建批次
        expense_csv = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "V301,2026-02-01,销售部,差旅住宿,携程商旅,1000.00,出差住宿",
                "V302,2026-02-02,行政部,办公用品,得力办公,250.00,文具采购",
            ]
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("exp.csv", expense_csv, "text/csv")})
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        # 未对账前查询 GET -> 404
        assert client.get(f"/api/v1/batches/{batch_id}/reconciliation").status_code == 404
        # 不存在批次 -> 404
        assert client.get("/api/v1/batches/999999/reconciliation").status_code == 404

        bank_csv = "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "B301,2026-02-01,携程商旅,1000.00,V301,精准付款",
                "B302,2026-02-04,得力办公,250.00,,T+2清算",
            ]
        ).encode("utf-8-sig")

        # 非法容差天数 -> 400
        bad_tol = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            params={"date_tolerance_days": 20},
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        )
        assert bad_tol.status_code == 400

        # 非 .csv 文件 -> 400
        bad_ext = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            files={"file": ("bank.txt", bank_csv, "text/plain")},
        )
        assert bad_ext.status_code == 400

        # 不存在批次上传对账 -> 404
        missing_batch = client.post(
            "/api/v1/batches/999999/reconcile",
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        )
        assert missing_batch.status_code == 404

        # 正常上传对账 -> 200
        ok_post = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            params={"date_tolerance_days": 3},
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        )
        assert ok_post.status_code == 200
        payload = ok_post.json()
        assert payload["summary"]["matched_count"] == 2
        assert payload["summary"]["book_total"] == "1250.00"
        assert payload["summary"]["bank_total"] == "1250.00"
        assert payload["summary"]["is_balanced"] is True

        # 落库后 GET 查询 -> 200
        ok_get = client.get(f"/api/v1/batches/{batch_id}/reconciliation")
        assert ok_get.status_code == 200
        assert ok_get.json()["summary"]["matched_count"] == 2
    finally:
        app.dependency_overrides.clear()


def test_frontend_client_reconciliation_mock_transport() -> None:
    """场景 7：前端 LedgerGuardAPIClient 银企对账方法 MockTransport 离线测试。"""
    captured: list[tuple[str, str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, request.url.path, str(request.url.query)))
        if request.url.path == "/api/v1/batches/5/reconcile":
            return httpx.Response(
                200,
                content=json.dumps(
                    {
                        "batch_id": 5,
                        "summary": {"book_total": "100.00", "bank_total": "100.00", "match_rate": 100.0},
                        "items": [],
                    }
                ).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
        if request.url.path == "/api/v1/batches/5/reconciliation":
            return httpx.Response(
                404,
                content=json.dumps({"detail": "批次 batch_id=5 尚未执行银企对账"}).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
        return httpx.Response(404)

    api = LedgerGuardAPIClient(base_url="http://mock.local", transport=httpx.MockTransport(handler))
    res = api.upload_bank_reconciliation(5, "bank.csv", b"a,b\n1,2\n", date_tolerance_days=5)
    assert res["batch_id"] == 5
    assert ("POST", "/api/v1/batches/5/reconcile", "b'date_tolerance_days=5'") in captured

    with pytest.raises(APIClientError) as exc_info:
        api.get_batch_reconciliation(5)
    assert exc_info.value.status_code == 404


def test_v22_architecture_guard_and_xss_safety() -> None:
    """场景 8：架构红线守卫（frontend/ 零 import src）与 XSS HTML 转义防护。"""
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content, f"{py_file.name} 违反前后端分离红线"
        assert "from src" not in content, f"{py_file.name} 违反前后端分离红线"

    rendered = render_kpi_card('<script>alert("xss")</script>', "¥0.00", "")
    assert "&lt;script&gt;" in rendered
    assert "<script>" not in rendered
