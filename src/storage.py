"""SQLite 数据访问层（v0.2）：只使用 Python 标准库，手写规范原生 SQL。

核心规范：
1. 每次获取连接显式执行 `PRAGMA foreign_keys = ON;`，确保外键约束真正生效。
2. 金融金额严禁用 REAL/float 存储，统一用 INTEGER 分（amount_cents）与 Decimal 元精确互转。
3. 告警明细含 Decimal 字段时，写入 JSON 采用 default=str 与 ensure_ascii=False，绝不退回 float。
4. 全部写入在单个事务（with conn:）中原子完成，全部 SQL 参数严格使用 `?` 占位符。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

CENT_FACTOR = Decimal("100")
CENT_QUANT = Decimal("0.01")


def yuan_to_cents(amount: Decimal) -> int:
    """将精确的 Decimal 元转换为 INTEGER 分（例如 Decimal('19.99') -> 1999）。"""
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
    quantized = amount.quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
    return int(quantized * CENT_FACTOR)


def cents_to_yuan(amount_cents: int) -> Decimal:
    """将 INTEGER 分还原为精确的 Decimal 元（例如 1999 -> Decimal('19.99')）。"""
    return (Decimal(amount_cents) / CENT_FACTOR).quantize(CENT_QUANT)


def serialize_details(details: Any) -> str:
    """安全序列化告警明细为 JSON 字符串，支持 Decimal 且保留中文。"""
    return json.dumps(details, default=str, ensure_ascii=False)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """获取 SQLite 连接并显式开启外键约束。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | Path) -> None:
    """幂等初始化 3 张关联表：import_batches、expenses、audit_alerts。"""
    conn = get_connection(db_path)
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS import_batches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_file TEXT NOT NULL,
                    imported_at TEXT NOT NULL,
                    total_rows INTEGER NOT NULL,
                    clean_rows INTEGER NOT NULL,
                    dirty_rows INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    row_number INTEGER NOT NULL,
                    voucher_id TEXT NOT NULL,
                    expense_date TEXT NOT NULL,
                    department TEXT NOT NULL,
                    category TEXT NOT NULL,
                    vendor TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    note TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );

                CREATE TABLE IF NOT EXISTS audit_alerts (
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
    finally:
        conn.close()


def save_audit_run(
    db_path: str | Path,
    source_file: str,
    clean_records: list[dict[str, Any]],
    dirty_records: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
) -> int:
    """在同一个原子事务中写入批次、合法流水与告警记录，并返回 batch_id。"""
    now_iso = _utc_now_iso()
    total_rows = len(clean_records) + len(dirty_records)
    clean_count = len(clean_records)
    dirty_count = len(dirty_records)

    conn = get_connection(db_path)
    try:
        with conn:
            cursor = conn.execute(
                """
                INSERT INTO import_batches (
                    source_file, imported_at, total_rows, clean_rows, dirty_rows
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (str(source_file), now_iso, total_rows, clean_count, dirty_count),
            )
            batch_id = int(cursor.lastrowid)

            expense_params = [
                (
                    batch_id,
                    int(rec["row_number"]),
                    str(rec["voucher_id"]),
                    str(rec["expense_date"]),
                    str(rec["department"]),
                    str(rec["category"]),
                    str(rec["vendor"]),
                    yuan_to_cents(rec["amount"]),
                    str(rec.get("note", "")),
                )
                for rec in clean_records
            ]
            if expense_params:
                conn.executemany(
                    """
                    INSERT INTO expenses (
                        batch_id, row_number, voucher_id, expense_date,
                        department, category, vendor, amount_cents, note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    expense_params,
                )

            alert_params = [
                (
                    batch_id,
                    str(alert["rule_name"]),
                    str(alert["summary"]),
                    serialize_details(alert.get("details", {})),
                    now_iso,
                )
                for alert in alerts
            ]
            if alert_params:
                conn.executemany(
                    """
                    INSERT INTO audit_alerts (
                        batch_id, rule_name, summary, details_json, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    alert_params,
                )

        return batch_id
    finally:
        conn.close()


def get_department_summary(db_path: str | Path, batch_id: int) -> list[dict[str, Any]]:
    """使用原生 SQL 聚合查询指定批次各部门的合法报销笔数与总金额（按总额降序）。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                department,
                COUNT(*) AS expense_count,
                SUM(amount_cents) AS total_amount_cents
            FROM expenses
            WHERE batch_id = ?
            GROUP BY department
            ORDER BY total_amount_cents DESC, department ASC
            """,
            (batch_id,),
        ).fetchall()

        return [
            {
                "department": row["department"],
                "expense_count": int(row["expense_count"]),
                "total_amount_cents": int(row["total_amount_cents"]),
                "total_amount": cents_to_yuan(int(row["total_amount_cents"])),
            }
            for row in rows
        ]
    finally:
        conn.close()


def get_batch_alerts(db_path: str | Path, batch_id: int) -> list[dict[str, Any]]:
    """按 batch_id 查询落库的告警记录，并将 details_json 反序列化为 Python 对象。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, batch_id, rule_name, summary, details_json, created_at
            FROM audit_alerts
            WHERE batch_id = ?
            ORDER BY id ASC
            """,
            (batch_id,),
        ).fetchall()

        return [
            {
                "id": int(row["id"]),
                "batch_id": int(row["batch_id"]),
                "rule_name": row["rule_name"],
                "summary": row["summary"],
                "details": json.loads(row["details_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def batch_exists(db_path: str | Path, batch_id: int) -> bool:
    """只读辅助函数：检查指定 batch_id 是否存在于 import_batches 表。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM import_batches WHERE id = ? LIMIT 1",
            (batch_id,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def get_batch(db_path: str | Path, batch_id: int) -> dict[str, Any] | None:
    """只读辅助函数：按 batch_id 查询单条导入批次基础信息，不存在则返回 None。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT id, source_file, imported_at, total_rows, clean_rows, dirty_rows
            FROM import_batches
            WHERE id = ?
            LIMIT 1
            """,
            (batch_id,),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "source_file": row["source_file"],
            "imported_at": row["imported_at"],
            "total_rows": int(row["total_rows"]),
            "clean_rows": int(row["clean_rows"]),
            "dirty_rows": int(row["dirty_rows"]),
        }
    finally:
        conn.close()


def get_batch_expenses(db_path: str | Path, batch_id: int) -> list[dict[str, Any]]:
    """只读辅助函数：按 batch_id 查询该批次全部合法入库的原始流水明细（按原始行号升序）。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                row_number, voucher_id, expense_date, department,
                category, vendor, amount_cents, note
            FROM expenses
            WHERE batch_id = ?
            ORDER BY row_number ASC
            """,
            (batch_id,),
        ).fetchall()
        return [
            {
                "row_number": int(row["row_number"]),
                "voucher_id": row["voucher_id"],
                "expense_date": row["expense_date"],
                "department": row["department"],
                "category": row["category"],
                "vendor": row["vendor"],
                "amount_cents": int(row["amount_cents"]),
                "amount": cents_to_yuan(int(row["amount_cents"])),
                "note": row["note"],
            }
            for row in rows
        ]
    finally:
        conn.close()
