"""LedgerGuard v0.2 SQLite 存储层自动化测试（仅使用 pytest tmp_path 临时库）。"""

import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from src.storage import (
    cents_to_yuan,
    get_batch_alerts,
    get_connection,
    get_department_summary,
    init_db,
    save_audit_run,
    yuan_to_cents,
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


def test_init_db_idempotent(tmp_path: Path) -> None:
    """场景 1：init_db 正常建表且重复调用幂等不报错。"""
    db_path = tmp_path / "test_init.db"

    init_db(db_path)
    init_db(db_path)  # 第二次调用必须幂等

    conn = get_connection(db_path)
    try:
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    finally:
        conn.close()

    assert {"import_batches", "expenses", "audit_alerts"}.issubset(tables)


def test_foreign_key_constraint_enforced(tmp_path: Path) -> None:
    """场景 2：外键约束生效，向 expenses 插入不存在的 batch_id 触发 IntegrityError。"""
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
    """场景 3：Decimal('19.99') 落库为 1999 分且还原无精度漂移，三表条数准确。"""
    db_path = tmp_path / "test_precision.db"
    init_db(db_path)

    clean_records = [
        _sample_record(2, "V001", "行政部", "19.99"),
        _sample_record(3, "V002", "研发部", "0.10"),
        _sample_record(4, "V003", "研发部", "0.20"),
    ]
    dirty_records = [{"row_number": 5, "voucher_id": "V004", "reasons": ["金额缺失"]}]
    alerts = [
        {
            "rule_name": "duplicate_claims",
            "summary": "测试告警",
            "details": {"count": 2},
        }
    ]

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
    """场景 4：包含 Decimal 字段的告警可安全序列化入库并正常反序列化读出。"""
    db_path = tmp_path / "test_decimal_json.db"
    init_db(db_path)

    alerts = [
        {
            "rule_name": "split_approvals",
            "summary": "拆单合计 5300.00",
            "details": {
                "group": {
                    "expense_date": "2026-02-01",
                    "department": "市场部",
                    "vendor": "齐心办公",
                },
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
    assert loaded[0]["rule_name"] == "split_approvals"
    assert loaded[0]["details"]["total_amount"] == "5300.00"
    assert loaded[0]["details"]["threshold"] == "5000"
    assert loaded[1]["rule_name"] == "amount_outliers"
    assert loaded[1]["details"]["amount"] == "28600.00"
    assert loaded[1]["details"]["upper_bound"] == "670.89"


def test_get_department_summary_sql_aggregation(tmp_path: Path) -> None:
    """场景 5：SQL 聚合返回的各部门笔数、总金额与排序结果准确无误。"""
    db_path = tmp_path / "test_summary.db"
    init_db(db_path)

    batch1_records = [
        _sample_record(2, "V101", "行政部", "100.10"),
        _sample_record(3, "V102", "行政部", "200.20"),
        _sample_record(4, "V103", "研发部", "500.00"),
        _sample_record(5, "V104", "市场部", "19.99"),
    ]
    batch1_id = save_audit_run(db_path, "batch1.csv", batch1_records, [], [])

    # 写入第二个批次，验证 WHERE batch_id = ? 不会串数据
    batch2_records = [_sample_record(2, "V201", "研发部", "9999.00")]
    save_audit_run(db_path, "batch2.csv", batch2_records, [], [])

    summary = get_department_summary(db_path, batch1_id)

    assert summary == [
        {
            "department": "研发部",
            "expense_count": 1,
            "total_amount_cents": 50000,
            "total_amount": Decimal("500.00"),
        },
        {
            "department": "行政部",
            "expense_count": 2,
            "total_amount_cents": 30030,
            "total_amount": Decimal("300.30"),
        },
        {
            "department": "市场部",
            "expense_count": 1,
            "total_amount_cents": 1999,
            "total_amount": Decimal("19.99"),
        },
    ]
