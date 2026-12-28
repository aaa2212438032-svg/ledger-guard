"""SQLite WAL 持久化、无损迁移、软归档、只追加复核与批次留痕、原地重审测试套件。"""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from src.api import app, get_db_path, get_llm_client
from src.storage import (
    cents_to_yuan,
    get_batch_alerts,
    get_connection,
    get_department_summary,
    init_db,
    save_audit_run,
    yuan_to_cents,
)

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class _DummyLLMClient:
    model_name = "mock-storage-llm"

    def __init__(self) -> None:
        self.calls = 0

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        return json.dumps(
            {
                "management_summary": "本批次已完成审计核查。",
                "finding_narratives": {},
                "positive_observations": ["核心费用类别明细完整。"],
                "scope_and_limitations": "仅针对本次导入流水开展程序核查。",
            },
            ensure_ascii=False,
        )


def _sample_record(
    row_number: int,
    voucher_id: str,
    department: str,
    amount: str,
    expense_date: str = "2026-01-10",
    category: str = "办公用品",
    vendor: str = "得力办公",
    note: str = "测试流水",
) -> dict:
    return {
        "row_number": row_number,
        "voucher_id": voucher_id,
        "expense_date": expense_date,
        "department": department,
        "category": category,
        "vendor": vendor,
        "amount": Decimal(amount),
        "note": note,
    }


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
        files={"file": ("sample_review.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code == 200
    body = resp.json()
    return body["batch_id"], body["alerts"]


def test_init_db_idempotent(tmp_path: Path) -> None:
    """init_db 正常建表且重复调用幂等不报错。"""
    db_path = tmp_path / "test_init.db"
    init_db(db_path)
    init_db(db_path)

    conn = get_connection(db_path)
    try:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
        }
    finally:
        conn.close()

    assert {"import_batches", "expenses", "audit_alerts"}.issubset(tables)


def test_foreign_key_constraint_enforced(tmp_path: Path) -> None:
    """外键约束生效，向 expenses 插入不存在的 batch_id 触发 IntegrityError。"""
    db_path = tmp_path / "test_fk.db"
    init_db(db_path)

    conn = get_connection(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO expenses (
                    batch_id, row_number, voucher_id, expense_date,
                    department, category, vendor, amount_cents, note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (99999, 2, "V999", "2026-01-01", "研发部", "办公用品", "得力办公", 1000, "非法批次"),
            )
    finally:
        conn.close()


def test_amount_cents_precision_and_row_counts(tmp_path: Path) -> None:
    """Decimal('19.99') 落库为 1999 分且还原无精度漂移，三表条数准确。"""
    db_path = tmp_path / "test_precision.db"
    init_db(db_path)

    clean_records = [
        _sample_record(2, "V001", "行政部", "19.99"),
        _sample_record(3, "V002", "研发部", "0.10"),
        _sample_record(4, "V003", "研发部", "0.20"),
    ]
    dirty_records = [{"row_number": 5, "voucher_id": "V004", "reasons": ["金额缺失"]}]
    alerts = [{"rule_name": "duplicate_claims", "summary": "测试告警", "details": {"count": 2}}]

    assert yuan_to_cents(Decimal("19.99")) == 1999
    assert cents_to_yuan(1999) == Decimal("19.99")

    batch_id = save_audit_run(db_path, "memory.csv", clean_records, dirty_records, alerts)
    assert isinstance(batch_id, int) and batch_id >= 1

    conn = get_connection(db_path)
    try:
        batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (batch_id,)).fetchone()
        expense_rows = conn.execute(
            "SELECT voucher_id, amount_cents FROM expenses WHERE batch_id = ? ORDER BY row_number",
            (batch_id,),
        ).fetchall()
        alert_count = conn.execute(
            "SELECT COUNT(*) AS cnt FROM audit_alerts WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()["cnt"]
    finally:
        conn.close()

    assert batch["total_rows"] == 4
    assert batch["clean_rows"] == 3
    assert batch["dirty_rows"] == 1
    assert [(r["voucher_id"], r["amount_cents"]) for r in expense_rows] == [
        ("V001", 1999),
        ("V002", 10),
        ("V003", 20),
    ]
    assert cents_to_yuan(expense_rows[0]["amount_cents"]) == Decimal("19.99")
    assert alert_count == 1


def test_decimal_json_serialization_in_alerts(tmp_path: Path) -> None:
    """包含 Decimal 字段的告警可安全序列化入库并正常反序列化读出。"""
    db_path = tmp_path / "test_decimal_json.db"
    init_db(db_path)

    alerts = [
        {
            "rule_name": "split_approvals",
            "summary": "拆单合计 5300.00",
            "details": {
                "group": {"expense_date": "2026-02-01", "department": "市场部", "vendor": "齐心办公"},
                "count": 2,
                "total_amount": Decimal("5300.00"),
                "threshold": Decimal("5000"),
            },
        },
        {
            "rule_name": "amount_outliers",
            "summary": "大额尖峰",
            "details": {
                "category": "办公用品",
                "amount": Decimal("28600.00"),
                "upper_bound": Decimal("670.89"),
            },
        },
    ]

    batch_id = save_audit_run(db_path, "memory.csv", [], [], alerts)
    loaded = get_batch_alerts(db_path, batch_id)

    assert len(loaded) == 2
    assert loaded[0]["details"]["total_amount"] == "5300.00"
    assert loaded[0]["details"]["threshold"] == "5000"
    assert loaded[1]["details"]["amount"] == "28600.00"
    assert loaded[1]["details"]["upper_bound"] == "670.89"


def test_get_department_summary_sql_aggregation(tmp_path: Path) -> None:
    """SQL 聚合返回的各部门笔数、总金额与排序结果准确且批次隔离。"""
    db_path = tmp_path / "test_summary.db"
    init_db(db_path)

    batch1_records = [
        _sample_record(2, "V101", "行政部", "100.10"),
        _sample_record(3, "V102", "行政部", "200.20"),
        _sample_record(4, "V103", "研发部", "500.00"),
        _sample_record(5, "V104", "市场部", "19.99"),
    ]
    batch1_id = save_audit_run(db_path, "batch1.csv", batch1_records, [], [])
    save_audit_run(db_path, "batch2.csv", [_sample_record(2, "V201", "研发部", "9999.00")], [], [])

    summary = get_department_summary(db_path, batch1_id)
    assert summary == [
        {"department": "研发部", "expense_count": 1, "total_amount_cents": 50000, "total_amount": Decimal("500.00")},
        {"department": "行政部", "expense_count": 2, "total_amount_cents": 30030, "total_amount": Decimal("300.30")},
        {"department": "市场部", "expense_count": 1, "total_amount_cents": 1999, "total_amount": Decimal("19.99")},
    ]


def test_legacy_db_non_destructive_migration(tmp_path: Path) -> None:
    """老库无损迁移：旧版 audit_alerts 表缺少 4 个复核字段时，init_db 自动补齐且老数据完好无损。"""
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

    init_db(db_path)
    init_db(db_path)

    alerts = get_batch_alerts(db_path, 1)
    assert len(alerts) == 1
    assert alerts[0]["summary"] == "老库历史重复告警"
    assert alerts[0]["review_status"] == "PENDING"
    assert alerts[0]["reviewer"] == ""
    assert alerts[0]["review_comment"] == ""
    assert alerts[0]["reviewed_at"] == ""


def test_patch_alert_review_persistence_and_timestamps(tmp_path: Path) -> None:
    """PATCH 复核接口将告警更新为 CONFIRMED 与 FALSE_POSITIVE，二次查询确认持久化与时间戳。"""
    db_path = tmp_path / "review.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        batch_id, alerts = _upload_sample_batch(client)
        assert len(alerts) >= 2

        id_1, id_2 = alerts[0]["id"], alerts[1]["id"]
        r1 = client.patch(
            f"/api/v1/alerts/{id_1}/review",
            json={"review_status": "CONFIRMED", "reviewer": "王审计", "review_comment": "已核对原始凭证确认重复报销"},
        )
        assert r1.status_code == 200
        assert r1.json()["review_status"] == "CONFIRMED"
        assert r1.json()["reviewed_at"] != ""

        r2 = client.patch(
            f"/api/v1/alerts/{id_2}/review",
            json={"review_status": "FALSE_POSITIVE", "reviewer": "李复核", "review_comment": "事后已补交纸质发票"},
        )
        assert r2.status_code == 200
        assert r2.json()["review_status"] == "FALSE_POSITIVE"

        check = client.get(f"/api/v1/batches/{batch_id}/alerts")
        by_id = {a["id"]: a for a in check.json()["alerts"]}
        assert by_id[id_1]["review_status"] == "CONFIRMED"
        assert by_id[id_1]["reviewer"] == "王审计"
        assert by_id[id_2]["review_status"] == "FALSE_POSITIVE"
    finally:
        app.dependency_overrides.clear()


def test_patch_alert_review_invalid_status_and_404(tmp_path: Path) -> None:
    """非法复核状态返回 400/422，不存在的 alert_id 返回 404。"""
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


def test_list_batches_api_order_and_review_counts(tmp_path: Path) -> None:
    """GET /api/v1/batches 返回降序批次列表、告警数与已复核数。"""
    db_path = tmp_path / "batches_order.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"])
        ws.append(["A1", date(2026, 3, 5), "销售部", "差旅住宿", "携程", 1000.00, "x"])
        ws.append(["A2", date(2026, 3, 5), "销售部", "差旅住宿", "携程", 1000.00, "y"])
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        b1 = buf.getvalue()

        r1 = client.post("/api/v1/audit/upload", files={"file": ("first.xlsx", b1, _XLSX_MIME)}).json()
        alert_id = r1["alerts"][0]["id"]
        client.patch(
            f"/api/v1/alerts/{alert_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "已确认"},
        )
        r2 = client.post("/api/v1/audit/upload", files={"file": ("second.xlsx", b1, _XLSX_MIME)}).json()

        listed = client.get("/api/v1/batches")
        assert listed.status_code == 200
        batches = listed.json()["batches"]
        assert len(batches) == 2
        assert batches[0]["id"] == r2["batch_id"]
        assert batches[0]["reviewed_count"] == 0
        assert batches[1]["id"] == r1["batch_id"]
        assert batches[1]["alert_count"] == 1
        assert batches[1]["reviewed_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_metadata_report_reaudit_and_delete(tmp_path: Path) -> None:
    """批次元数据与报告持久化、原地重审清空旧报告与批次级联删除。"""
    db_path = tmp_path / "metadata_reaudit.db"
    fake_llm = _DummyLLMClient()
    app.dependency_overrides[get_db_path] = lambda: db_path
    app.dependency_overrides[get_llm_client] = lambda: fake_llm
    try:
        client = TestClient(app)
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "V001,2026-03-02,研发部,云服务,阿里云,1200.00,常规支出",
                "V002,2026-03-02,研发部,云服务,阿里云,1200.00,常规支出",
                "V003,2026-03-03,市场部,差旅费,携程商旅,3200.00,客户拜访",
                "V004,2026-03-04,市场部,差旅费,携程商旅,2400.00,客户拜访",
                "V005,2026-03-05,行政部,办公用品,京东,abc,非法金额行",
            ]
        ).encode("utf-8")

        up = client.post(
            "/api/v1/audit/upload?split_window_days=3&split_threshold=5000",
            files={"file": ("sample.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]
        assert up.json()["dirty_rows"] == 1

        meta = client.get(f"/api/v1/batches/{batch_id}/metadata")
        assert meta.status_code == 200
        assert meta.json()["dirty_records"][0]["voucher_id"] == "V005"
        assert meta.json()["audit_params"]["split_window_days"] == 3

        assert client.get(f"/api/v1/batches/{batch_id}/report").status_code == 404

        gen = client.post(f"/api/v1/batches/{batch_id}/report")
        assert gen.status_code == 200
        calls_after_gen = fake_llm.calls
        assert calls_after_gen >= 1

        saved_rep = client.get(f"/api/v1/batches/{batch_id}/report")
        assert saved_rep.status_code == 200
        assert fake_llm.calls == calls_after_gen

        reaudit = client.post(
            f"/api/v1/batches/{batch_id}/reaudit",
            json={
                "split_window_days": 3,
                "split_threshold": "10000",
                "materiality_threshold": "500",
                "enable_timing_rules": False,
                "enable_keyword_rules": False,
                "enable_fuzzy_vendor": True,
                "duplicate_date_tolerance": 1,
                "outlier_method": "log_iqr",
                "min_group_size": 5,
                "exempt_travel_weekend": False,
            },
        )
        assert reaudit.status_code == 200
        assert "split_approvals_window" not in {a["rule_name"] for a in reaudit.json()["alerts"]}
        assert client.get(f"/api/v1/batches/{batch_id}/report").status_code == 404

        deleted = client.delete(f"/api/v1/batches/{batch_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "batch_id": batch_id}
        assert client.delete(f"/api/v1/batches/{batch_id}").status_code == 404
        assert client.get(f"/api/v1/batches/{batch_id}/metadata").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_append_only_review_logs_and_cross_batch_vendor_history(tmp_path: Path) -> None:
    """连续复核严格追加多条不可变 review_logs；跨批次历史计数准确排除当前批次自身。"""
    db_path = tmp_path / "logs_hist.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        csv1 = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "B1-01,2026-01-10,销售部,差旅费,携程商旅,1280.00,出差1",
                "B1-02,2026-01-10,销售部,差旅费,携程商旅,1280.00,出差2",
            ]
        ).encode("utf-8")
        b1 = client.post("/api/v1/audit/upload", files={"file": ("b1.csv", csv1, "text/csv")}).json()
        b1_id, alert1_id = b1["batch_id"], b1["alerts"][0]["id"]

        client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "初核确认重复"},
        )
        client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "FALSE_POSITIVE", "reviewer": "张复核", "review_comment": "暂存争议"},
        )
        client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "陈经理", "review_comment": "复核终审确认发现"},
        )

        logs = client.get(f"/api/v1/alerts/{alert1_id}/logs").json()["logs"]
        assert [(l["old_status"], l["new_status"], l["reviewer"]) for l in logs] == [
            ("PENDING", "CONFIRMED", "李审计"),
            ("CONFIRMED", "FALSE_POSITIVE", "张复核"),
            ("FALSE_POSITIVE", "CONFIRMED", "陈经理"),
        ]

        csv2 = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "B2-01,2026-02-12,销售部,差旅费,携程旅行网（上海）有限公司,1560.00,出差A",
                "B2-02,2026-02-12,销售部,差旅费,携程旅行网（上海）有限公司,1560.00,出差B",
            ]
        ).encode("utf-8")
        b2 = client.post("/api/v1/audit/upload", files={"file": ("b2.csv", csv2, "text/csv")}).json()
        b2_id, alert2_id = b2["batch_id"], b2["alerts"][0]["id"]
        client.patch(
            f"/api/v1/alerts/{alert2_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "再次确认重复"},
        )

        hdata = client.get(
            f"/api/v1/vendors/history?vendor_name=携程旅行网（上海）有限公司&exclude_batch_id={b2_id}"
        ).json()
        assert hdata["prior_confirmed_count"] == 1
        assert hdata["prior_batch_count"] == 1
        assert hdata["latest_batch_id"] == b1_id

        b2_alerts = client.get(f"/api/v1/batches/{b2_id}/alerts").json()["alerts"]
        assert b2_alerts[0]["vendor_history"]["prior_confirmed_count"] == 1
        assert b2_alerts[0]["vendor_history"]["prior_batch_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_sqlite_wal_mode_and_legacy_db_soft_archive_migration(tmp_path: Path) -> None:
    """验证 SQLite WAL 并发模式自动生效，且老库无损迁移新增软归档字段。"""
    db_path = tmp_path / "legacy_wal.db"
    raw_conn = sqlite3.connect(str(db_path))
    raw_conn.executescript(
        """
        CREATE TABLE import_batches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_file TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            total_rows INTEGER NOT NULL,
            clean_rows INTEGER NOT NULL,
            dirty_rows INTEGER NOT NULL
        );
        INSERT INTO import_batches (source_file, imported_at, total_rows, clean_rows, dirty_rows)
        VALUES ('old_batch.csv', '2026-01-01T00:00:00+00:00', 10, 10, 0);
        """
    )
    raw_conn.commit()
    raw_conn.close()

    init_db(db_path)

    conn = get_connection(db_path)
    try:
        assert str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(import_batches);").fetchall()}
        assert {"is_archived", "archived_at", "archived_by", "archive_reason"}.issubset(cols)
        old_row = conn.execute("SELECT * FROM import_batches WHERE id = 1").fetchone()
        assert old_row is not None
        assert old_row["source_file"] == "old_batch.csv"
        assert int(old_row["is_archived"]) == 0
    finally:
        conn.close()


def test_soft_archive_restore_and_immutable_batch_audit_logs(tmp_path: Path) -> None:
    """验证软归档隐藏日常列表、include_archived 可见、恢复无损及只追加操作留痕。"""
    db_path = tmp_path / "soft_archive.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-A1,2026-03-02,财务部,办公用品,得力文具,600.00,常规办公采购\n"
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("archive_case.csv", exp_csv, "text/csv")})
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        assert [b["id"] for b in client.get("/api/v1/batches").json()["batches"]] == [batch_id]

        arch = client.post(
            f"/api/v1/batches/{batch_id}/archive",
            json={"operator": "王审", "reason": "一季度专项审计结项"},
        )
        assert arch.status_code == 200
        assert arch.json()["is_archived"] is True

        assert client.get("/api/v1/batches").json()["batches"] == []
        all_list = client.get("/api/v1/batches?include_archived=true").json()["batches"]
        assert len(all_list) == 1 and all_list[0]["is_archived"] is True
        assert client.get(f"/api/v1/batches/{batch_id}/expenses").json()["expense_count"] == 1

        rest = client.post(
            f"/api/v1/batches/{batch_id}/restore",
            json={"operator": "王审", "reason": "复核补充底稿"},
        )
        assert rest.status_code == 200 and rest.json()["is_archived"] is False

        logs = client.get(f"/api/v1/batches/{batch_id}/audit-logs").json()["logs"]
        assert [lg["action"] for lg in logs] == ["IMPORT", "ARCHIVE", "RESTORE"]
        assert logs[1]["operator"] == "王审"

        deleted = client.delete(f"/api/v1/batches/{batch_id}")
        assert deleted.status_code == 200
        after_del_logs = client.get(f"/api/v1/batches/{batch_id}/audit-logs").json()["logs"]
        assert [lg["action"] for lg in after_del_logs] == ["IMPORT", "ARCHIVE", "RESTORE", "DELETE"]
    finally:
        app.dependency_overrides.clear()


def test_reaudit_and_rerun_preserve_reversals_and_missing_columns(tmp_path: Path) -> None:
    """重跑审计时：已红字冲销配对的原单不得复活；缺列导入不得产生假告警。"""
    db_path = tmp_path / "reaudit_preserve.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        rev_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-R1,2026-03-02,销售部,办公用品,晨光文具,1200.00,无票暂估采购\n"
            "V-R2,2026-03-03,销售部,办公用品,晨光文具,-1200.00,冲销错误单据\n"
            "V-OK,2026-03-04,销售部,办公用品,晨光文具,800.00,正常办公采购\n"
        ).encode("utf-8-sig")
        up = client.post(
            "/api/v1/audit/upload?allow_reversals=true&enable_keyword_rules=true",
            files={"file": ("rev.csv", rev_csv, "text/csv")},
        )
        assert up.status_code == 200
        assert len(up.json()["reversal_pairs"]) == 1
        assert up.json()["alert_count"] == 0
        rev_batch_id = up.json()["batch_id"]

        re_resp = client.post(
            f"/api/v1/batches/{rev_batch_id}/reaudit",
            json={
                "split_window_days": 3,
                "materiality_threshold": "0",
                "enable_timing_rules": True,
                "enable_keyword_rules": True,
                "enable_fuzzy_vendor": True,
                "duplicate_date_tolerance": 1,
                "outlier_method": "log_iqr",
                "min_group_size": 5,
                "split_threshold": "5000",
                "exempt_travel_weekend": False,
                "enable_near_threshold": True,
                "near_threshold_min_count": 2,
            },
        )
        assert re_resp.status_code == 200 and re_resp.json()["alert_count"] == 0
        assert client.post(f"/api/v1/batches/{rev_batch_id}/rerun-rules").json()["alert_count"] == 0

        minimal_csv = "单号,部门,费用金额\nM-1,研发部,3000.00\nM-2,研发部,3000.00\n".encode("utf-8-sig")
        commit_resp = client.post(
            "/api/v1/ingest/commit",
            files={"file": ("minimal.csv", minimal_csv, "text/csv")},
            data={
                "sheet_name": "Sheet1",
                "header_row_index": "0",
                "column_mapping_json": json.dumps(
                    {"voucher_id": "单号", "department": "部门", "amount": "费用金额"},
                    ensure_ascii=False,
                ),
                "enable_timing_rules": "true",
                "enable_keyword_rules": "true",
                "materiality_threshold": "0",
            },
        )
        assert commit_resp.status_code == 200
        min_batch_id = commit_resp.json()["batch_id"]
        assert commit_resp.json()["alert_count"] == 0

        rerun_min = client.post(f"/api/v1/batches/{min_batch_id}/rerun-rules")
        assert rerun_min.status_code == 200 and rerun_min.json()["alert_count"] == 0
        meta_after = client.get(f"/api/v1/batches/{min_batch_id}/metadata").json()
        assert meta_after["audit_params"]["has_vendor"] is False
        assert meta_after["audit_params"]["has_date"] is False
        assert meta_after["audit_params"]["has_note"] is False
    finally:
        app.dependency_overrides.clear()
