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

from src.normalizer import normalize_vendor_name

CENT_FACTOR = Decimal("100")
CENT_QUANT = Decimal("0.01")
VALID_REVIEW_STATUSES = ("PENDING", "CONFIRMED", "FALSE_POSITIVE")

_ALERT_REVIEW_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("review_status", "TEXT NOT NULL DEFAULT 'PENDING'"),
    ("reviewer", "TEXT NOT NULL DEFAULT ''"),
    ("review_comment", "TEXT NOT NULL DEFAULT ''"),
    ("reviewed_at", "TEXT NOT NULL DEFAULT ''"),
)

_BATCH_ARCHIVE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("is_archived", "INTEGER NOT NULL DEFAULT 0"),
    ("archived_at", "TEXT NOT NULL DEFAULT ''"),
    ("archived_by", "TEXT NOT NULL DEFAULT ''"),
    ("archive_reason", "TEXT NOT NULL DEFAULT ''"),
)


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
    """获取 SQLite 连接：显式开启外键约束、WAL 并发读写模式与 5 秒锁等待超时。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def init_db(db_path: str | Path) -> None:
    """幂等初始化 5 张关联表：import_batches、expenses、audit_alerts、bank_statements、reconciliation_results。"""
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
                    dirty_rows INTEGER NOT NULL,
                    is_archived INTEGER NOT NULL DEFAULT 0,
                    archived_at TEXT NOT NULL DEFAULT '',
                    archived_by TEXT NOT NULL DEFAULT '',
                    archive_reason TEXT NOT NULL DEFAULT ''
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
                    review_status TEXT NOT NULL DEFAULT 'PENDING',
                    reviewer TEXT NOT NULL DEFAULT '',
                    review_comment TEXT NOT NULL DEFAULT '',
                    reviewed_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );

                CREATE TABLE IF NOT EXISTS bank_statements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    row_number INTEGER NOT NULL,
                    bank_tx_id TEXT NOT NULL,
                    tx_date TEXT NOT NULL,
                    counterparty TEXT NOT NULL,
                    amount_cents INTEGER NOT NULL,
                    ref_voucher_id TEXT NOT NULL,
                    memo TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );

                CREATE TABLE IF NOT EXISTS reconciliation_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    match_status TEXT NOT NULL,
                    expense_id INTEGER NULL,
                    bank_statement_id INTEGER NULL,
                    book_amount_cents INTEGER NOT NULL,
                    bank_amount_cents INTEGER NOT NULL,
                    diff_cents INTEGER NOT NULL,
                    match_note TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id),
                    FOREIGN KEY (expense_id) REFERENCES expenses(id),
                    FOREIGN KEY (bank_statement_id) REFERENCES bank_statements(id)
                );

                CREATE TABLE IF NOT EXISTS import_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    template_name TEXT NOT NULL,
                    file_kind TEXT NOT NULL,
                    header_signature TEXT NOT NULL,
                    mapping_json TEXT NOT NULL,
                    header_row_index INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS batch_metadata (
                    batch_id INTEGER PRIMARY KEY,
                    dirty_records_json TEXT NOT NULL DEFAULT '[]',
                    reversal_pairs_json TEXT NOT NULL DEFAULT '[]',
                    unmatched_reversals_json TEXT NOT NULL DEFAULT '[]',
                    skipped_procedures_json TEXT NOT NULL DEFAULT '[]',
                    audit_params_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );

                CREATE TABLE IF NOT EXISTS batch_reports (
                    batch_id INTEGER PRIMARY KEY,
                    report_json TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    FOREIGN KEY (batch_id) REFERENCES import_batches(id)
                );

                CREATE TABLE IF NOT EXISTS category_thresholds (
                    category TEXT PRIMARY KEY,
                    threshold_cents INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vendor_whitelist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vendor_name TEXT NOT NULL UNIQUE,
                    normalized_vendor TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    added_by TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_vendor_whitelist_norm
                    ON vendor_whitelist(normalized_vendor);

                CREATE TABLE IF NOT EXISTS custom_keywords (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    keyword TEXT NOT NULL UNIQUE,
                    risk_level TEXT NOT NULL DEFAULT '中风险',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS review_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id INTEGER NULL,
                    batch_id INTEGER NOT NULL,
                    voucher_id TEXT NOT NULL DEFAULT '',
                    old_status TEXT NOT NULL,
                    new_status TEXT NOT NULL,
                    reviewer TEXT NOT NULL DEFAULT '',
                    comment TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (alert_id) REFERENCES audit_alerts(id) ON DELETE SET NULL
                );
                CREATE INDEX IF NOT EXISTS idx_review_logs_alert
                    ON review_logs(alert_id, id);

                CREATE TABLE IF NOT EXISTS batch_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    source_file TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    operator TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_batch_audit_logs_batch
                    ON batch_audit_logs(batch_id, id);
                """
            )
            # 幂等无损增量迁移：兼容 v0.2-v2.2 老库中尚未包含复核字段的 audit_alerts 表
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(audit_alerts)").fetchall()
            }
            for col_name, col_def in _ALERT_REVIEW_MIGRATIONS:
                if col_name not in existing_cols:
                    conn.execute(
                        f"ALTER TABLE audit_alerts ADD COLUMN {col_name} {col_def}"
                    )
            # 幂等无损增量迁移：兼容老库中尚未包含软归档字段的 import_batches 表
            batch_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(import_batches)").fetchall()
            }
            for col_name, col_def in _BATCH_ARCHIVE_MIGRATIONS:
                if col_name not in batch_cols:
                    conn.execute(
                        f"ALTER TABLE import_batches ADD COLUMN {col_name} {col_def}"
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
            conn.execute(
                """
                INSERT INTO batch_audit_logs (
                    batch_id, source_file, action, operator, reason, created_at
                ) VALUES (?, ?, 'IMPORT', '', ?, ?)
                """,
                (
                    batch_id,
                    str(source_file),
                    f"导入有效样本 {clean_count} 笔，剔除 {dirty_count} 条",
                    now_iso,
                ),
            )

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


def _row_to_alert_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "batch_id": int(row["batch_id"]),
        "rule_name": row["rule_name"],
        "summary": row["summary"],
        "details": json.loads(row["details_json"]),
        "created_at": row["created_at"],
        "review_status": row["review_status"] or "PENDING",
        "reviewer": row["reviewer"] or "",
        "review_comment": row["review_comment"] or "",
        "reviewed_at": row["reviewed_at"] or "",
    }


def get_batch_alerts(db_path: str | Path, batch_id: int) -> list[dict[str, Any]]:
    """按 batch_id 查询落库的告警记录（含人工复核字段），并将 details_json 反序列化为 Python 对象。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                id, batch_id, rule_name, summary, details_json, created_at,
                review_status, reviewer, review_comment, reviewed_at
            FROM audit_alerts
            WHERE batch_id = ?
            ORDER BY id ASC
            """,
            (batch_id,),
        ).fetchall()

        return [_row_to_alert_dict(row) for row in rows]
    finally:
        conn.close()


def get_alert_by_id(db_path: str | Path, alert_id: int) -> dict[str, Any] | None:
    """只读辅助函数：按 alert_id 查询单条告警及复核状态，不存在则返回 None。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT
                id, batch_id, rule_name, summary, details_json, created_at,
                review_status, reviewer, review_comment, reviewed_at
            FROM audit_alerts
            WHERE id = ?
            LIMIT 1
            """,
            (alert_id,),
        ).fetchone()
        if row is None:
            return None
        return _row_to_alert_dict(row)
    finally:
        conn.close()


def _extract_primary_voucher_id(details_json: str) -> str:
    try:
        details = json.loads(details_json or "{}")
    except ValueError:
        return ""
    if not isinstance(details, dict):
        return ""
    if isinstance(details.get("voucher_ids"), list) and details["voucher_ids"]:
        return str(details["voucher_ids"][0])
    if details.get("voucher_id"):
        return str(details["voucher_id"])
    return ""


def update_alert_review(
    db_path: str | Path,
    alert_id: int,
    review_status: str,
    reviewer: str,
    review_comment: str,
) -> dict[str, Any] | None:
    """更新指定告警的人工复核处置状态与说明，并在同一事务内只追加写入不可变 review_logs 留痕。"""
    if review_status not in VALID_REVIEW_STATUSES:
        raise ValueError(
            f"非法的复核状态：{review_status}，仅允许 {', '.join(VALID_REVIEW_STATUSES)}"
        )

    reviewed_at = _utc_now_iso()
    clean_reviewer = str(reviewer).strip()
    clean_comment = str(review_comment).strip()
    conn = get_connection(db_path)
    try:
        with conn:
            prev = conn.execute(
                """
                SELECT batch_id, details_json, review_status
                FROM audit_alerts
                WHERE id = ?
                LIMIT 1
                """,
                (alert_id,),
            ).fetchone()
            if prev is None:
                return None

            old_status = str(prev["review_status"] or "PENDING")
            voucher_id = _extract_primary_voucher_id(str(prev["details_json"] or "{}"))
            batch_id = int(prev["batch_id"])

            conn.execute(
                """
                UPDATE audit_alerts
                SET review_status = ?, reviewer = ?, review_comment = ?, reviewed_at = ?
                WHERE id = ?
                """,
                (
                    review_status,
                    clean_reviewer,
                    clean_comment,
                    reviewed_at,
                    alert_id,
                ),
            )
            conn.execute(
                """
                INSERT INTO review_logs (
                    alert_id, batch_id, voucher_id, old_status, new_status,
                    reviewer, comment, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert_id,
                    batch_id,
                    voucher_id,
                    old_status,
                    review_status,
                    clean_reviewer,
                    clean_comment,
                    reviewed_at,
                ),
            )

        row = conn.execute(
            """
            SELECT
                id, batch_id, rule_name, summary, details_json, created_at,
                review_status, reviewer, review_comment, reviewed_at
            FROM audit_alerts
            WHERE id = ?
            LIMIT 1
            """,
            (alert_id,),
        ).fetchone()
        return _row_to_alert_dict(row) if row is not None else None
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
                id, row_number, voucher_id, expense_date, department,
                category, vendor, amount_cents, note
            FROM expenses
            WHERE batch_id = ?
            ORDER BY row_number ASC
            """,
            (batch_id,),
        ).fetchall()
        return [
            {
                "id": int(row["id"]),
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


def save_bank_reconciliation(
    db_path: str | Path,
    batch_id: int,
    clean_bank_txs: list[dict[str, Any]],
    reconciliation_items: list[dict[str, Any]],
) -> None:
    """在同一事务内幂等覆写指定批次的银行流水与银企对账结果（全部使用 ? 参数化）。"""
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            # 先删子表再删父表，严格遵守外键约束并实现同批次重跑幂等覆盖
            conn.execute(
                "DELETE FROM reconciliation_results WHERE batch_id = ?",
                (batch_id,),
            )
            conn.execute(
                "DELETE FROM bank_statements WHERE batch_id = ?",
                (batch_id,),
            )

            bank_id_by_index: dict[int, int] = {}
            bank_id_by_tx_id: dict[str, int] = {}
            for idx, tx in enumerate(clean_bank_txs):
                amt_cents = (
                    int(tx["amount_cents"])
                    if "amount_cents" in tx and tx["amount_cents"] is not None
                    else yuan_to_cents(tx["amount"])
                )
                cur = conn.execute(
                    """
                    INSERT INTO bank_statements (
                        batch_id, row_number, bank_tx_id, tx_date,
                        counterparty, amount_cents, ref_voucher_id, memo, uploaded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        int(tx.get("row_number", idx + 2)),
                        str(tx["bank_tx_id"]),
                        str(tx["tx_date"]),
                        str(tx["counterparty"]),
                        amt_cents,
                        str(tx.get("ref_voucher_id", "")),
                        str(tx.get("memo", "")),
                        now_iso,
                    ),
                )
                inserted_id = int(cur.lastrowid)
                bank_id_by_index[idx] = inserted_id
                bank_id_by_tx_id[str(tx["bank_tx_id"])] = inserted_id

            result_params: list[tuple[Any, ...]] = []
            for item in reconciliation_items:
                expense_id = item.get("expense_id")
                if expense_id is not None:
                    expense_id = int(expense_id)

                bank_statement_id = item.get("bank_statement_id")
                if bank_statement_id is None and item.get("bank_tx_index") is not None:
                    bank_statement_id = bank_id_by_index.get(int(item["bank_tx_index"]))
                if bank_statement_id is None and item.get("bank_tx_id"):
                    bank_statement_id = bank_id_by_tx_id.get(str(item["bank_tx_id"]))
                if bank_statement_id is not None:
                    bank_statement_id = int(bank_statement_id)

                result_params.append(
                    (
                        batch_id,
                        str(item["match_status"]),
                        expense_id,
                        bank_statement_id,
                        int(item["book_amount_cents"]),
                        int(item["bank_amount_cents"]),
                        int(item["diff_cents"]),
                        str(item["match_note"]),
                        now_iso,
                    )
                )

            if result_params:
                conn.executemany(
                    """
                    INSERT INTO reconciliation_results (
                        batch_id, match_status, expense_id, bank_statement_id,
                        book_amount_cents, bank_amount_cents, diff_cents, match_note, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    result_params,
                )
    finally:
        conn.close()


def get_bank_reconciliation(db_path: str | Path, batch_id: int) -> dict[str, Any] | None:
    """使用原生 SQL LEFT JOIN 关联查询指定批次的银企对账汇总与明细，未对账则返回 None。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT
                r.id,
                r.batch_id,
                r.match_status,
                r.expense_id,
                r.bank_statement_id,
                r.book_amount_cents,
                r.bank_amount_cents,
                r.diff_cents,
                r.match_note,
                r.created_at,
                e.row_number AS expense_row_number,
                e.voucher_id,
                e.expense_date,
                e.department,
                e.vendor,
                b.row_number AS bank_row_number,
                b.bank_tx_id,
                b.tx_date,
                b.counterparty,
                b.ref_voucher_id,
                b.memo AS bank_memo
            FROM reconciliation_results r
            LEFT JOIN expenses e ON r.expense_id = e.id
            LEFT JOIN bank_statements b ON r.bank_statement_id = b.id
            WHERE r.batch_id = ?
            ORDER BY
                CASE r.match_status
                    WHEN 'AMOUNT_MISMATCH' THEN 1
                    WHEN 'BOOK_ONLY' THEN 2
                    WHEN 'BANK_ONLY' THEN 3
                    ELSE 4
                END,
                r.id ASC
            """,
            (batch_id,),
        ).fetchall()

        if not rows:
            return None

        items: list[dict[str, Any]] = []
        book_total_cents = 0
        bank_total_cents = 0
        matched_count = 0
        matched_amount_cents = 0
        matched_bank_amount_cents = 0
        mismatch_count = 0
        mismatch_book_cents = 0
        mismatch_bank_cents = 0
        book_only_count = 0
        book_only_amount_cents = 0
        bank_only_count = 0
        bank_only_amount_cents = 0
        total_book_records = 0
        matched_exp_ids: set[int] = set()
        all_book_exp_ids: set[int] = set()
        bank_stmt_ref_counts: dict[int, int] = {}
        exp_ref_counts: dict[int, int] = {}
        fee_adjusted_count = 0
        tax_adjusted_count = 0

        for row in rows:
            status = str(row["match_status"])
            book_c = int(row["book_amount_cents"])
            bank_c = int(row["bank_amount_cents"])
            diff_c = int(row["diff_cents"])
            eid_val = int(row["expense_id"]) if row["expense_id"] is not None else None

            book_total_cents += book_c
            bank_total_cents += bank_c

            if status == "MATCHED":
                matched_count += 1
                matched_amount_cents += book_c
                matched_bank_amount_cents += bank_c
                total_book_records += 1
                if eid_val is not None:
                    matched_exp_ids.add(eid_val)
                    all_book_exp_ids.add(eid_val)
                    exp_ref_counts[eid_val] = exp_ref_counts.get(eid_val, 0) + 1
                note_str = str(row["match_note"] or "")
                if "增值税" in note_str:
                    tax_adjusted_count += 1
                elif "手续费" in note_str or (
                    diff_c != 0
                    and "1对N分批付款" not in note_str
                    and "整证核销" not in note_str
                    and "N对1合并付款" not in note_str
                ):
                    fee_adjusted_count += 1
                if row["bank_statement_id"] is not None:
                    bsid = int(row["bank_statement_id"])
                    bank_stmt_ref_counts[bsid] = bank_stmt_ref_counts.get(bsid, 0) + 1
            elif status == "AMOUNT_MISMATCH":
                mismatch_count += 1
                mismatch_book_cents += book_c
                mismatch_bank_cents += bank_c
                total_book_records += 1
                if eid_val is not None:
                    all_book_exp_ids.add(eid_val)
            elif status == "BOOK_ONLY":
                book_only_count += 1
                book_only_amount_cents += book_c
                total_book_records += 1
                if eid_val is not None:
                    all_book_exp_ids.add(eid_val)
            elif status == "BANK_ONLY":
                bank_only_count += 1
                bank_only_amount_cents += bank_c

            items.append(
                {
                    "id": int(row["id"]),
                    "batch_id": int(row["batch_id"]),
                    "match_status": status,
                    "expense_id": int(row["expense_id"]) if row["expense_id"] is not None else None,
                    "bank_statement_id": (
                        int(row["bank_statement_id"]) if row["bank_statement_id"] is not None else None
                    ),
                    "voucher_id": row["voucher_id"],
                    "expense_date": row["expense_date"],
                    "department": row["department"],
                    "vendor": row["vendor"],
                    "bank_tx_id": row["bank_tx_id"],
                    "tx_date": row["tx_date"],
                    "counterparty": row["counterparty"],
                    "ref_voucher_id": row["ref_voucher_id"],
                    "book_amount_cents": book_c,
                    "book_amount": cents_to_yuan(book_c),
                    "bank_amount_cents": bank_c,
                    "bank_amount": cents_to_yuan(bank_c),
                    "diff_cents": diff_c,
                    "diff_amount": cents_to_yuan(diff_c),
                    "match_note": row["match_note"],
                    "created_at": row["created_at"],
                }
            )

        net_diff_cents = book_total_cents - bank_total_cents
        book_ok = (matched_amount_cents + mismatch_book_cents + book_only_amount_cents) == book_total_cents
        bank_ok = (matched_bank_amount_cents + mismatch_bank_cents + bank_only_amount_cents) == bank_total_cents
        diff_ok = sum(it["diff_cents"] for it in items) == net_diff_cents
        if all_book_exp_ids:
            match_rate = round(len(matched_exp_ids) / len(all_book_exp_ids) * 100.0, 2)
        else:
            match_rate = round(matched_count / total_book_records * 100.0, 2) if total_book_records > 0 else 0.0
        consolidated_group_count = sum(1 for cnt in bank_stmt_ref_counts.values() if cnt >= 2)
        split_payment_group_count = sum(1 for cnt in exp_ref_counts.values() if cnt >= 2)

        summary = {
            "book_total_cents": book_total_cents,
            "book_total": cents_to_yuan(book_total_cents),
            "bank_total_cents": bank_total_cents,
            "bank_total": cents_to_yuan(bank_total_cents),
            "net_diff_cents": net_diff_cents,
            "net_diff": cents_to_yuan(net_diff_cents),
            "matched_count": matched_count,
            "matched_amount_cents": matched_amount_cents,
            "matched_amount": cents_to_yuan(matched_amount_cents),
            "mismatch_count": mismatch_count,
            "book_only_count": book_only_count,
            "book_only_amount_cents": book_only_amount_cents,
            "book_only_amount": cents_to_yuan(book_only_amount_cents),
            "bank_only_count": bank_only_count,
            "bank_only_amount_cents": bank_only_amount_cents,
            "bank_only_amount": cents_to_yuan(bank_only_amount_cents),
            "match_rate": match_rate,
            "is_balanced": bool(book_ok and bank_ok and diff_ok),
            "consolidated_group_count": consolidated_group_count,
            "split_payment_group_count": split_payment_group_count,
            "fee_adjusted_count": fee_adjusted_count,
            "tax_adjusted_count": tax_adjusted_count,
        }

        return {
            "batch_id": batch_id,
            "summary": summary,
            "items": items,
        }
    finally:
        conn.close()


def list_batches(
    db_path: str | Path,
    limit: int = 50,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    """按 id 降序返回近期审计批次概况（默认仅返回在用批次，传 include_archived=True 可含已归档批次）。"""
    safe_limit = max(1, min(int(limit), 200))
    conn = get_connection(db_path)
    try:
        where_clause = "" if include_archived else "WHERE COALESCE(b.is_archived, 0) = 0"
        rows = conn.execute(
            f"""
            SELECT
                b.id,
                b.source_file,
                b.imported_at,
                b.total_rows,
                b.clean_rows,
                b.dirty_rows,
                COALESCE(b.is_archived, 0) AS is_archived,
                COALESCE(b.archived_at, '') AS archived_at,
                COALESCE(b.archive_reason, '') AS archive_reason,
                COUNT(a.id) AS alert_count,
                SUM(CASE WHEN a.review_status IN ('CONFIRMED', 'FALSE_POSITIVE') THEN 1 ELSE 0 END) AS reviewed_count
            FROM import_batches b
            LEFT JOIN audit_alerts a ON a.batch_id = b.id
            {where_clause}
            GROUP BY b.id
            ORDER BY b.id DESC
            LIMIT ?;
            """,
            (safe_limit,),
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "source_file": str(r["source_file"]),
                "imported_at": str(r["imported_at"]),
                "total_rows": int(r["total_rows"]),
                "clean_rows": int(r["clean_rows"]),
                "dirty_rows": int(r["dirty_rows"]),
                "alert_count": int(r["alert_count"] or 0),
                "reviewed_count": int(r["reviewed_count"] or 0),
                "is_archived": bool(r["is_archived"]),
                "archived_at": str(r["archived_at"] or ""),
                "archive_reason": str(r["archive_reason"] or ""),
            }
            for r in rows
        ]
    finally:
        conn.close()


def save_import_template(
    db_path: str | Path,
    template_name: str,
    file_kind: str,
    header_signature: str,
    mapping: dict[str, str],
    header_row_index: int = 0,
) -> dict[str, Any]:
    """保存或更新表头导入映射模板（供后续同格式账表自动复用）。"""
    clean_name = str(template_name or "").strip()
    if not clean_name:
        raise ValueError("模板名称不能为空")
    if file_kind not in ("expense", "bank"):
        raise ValueError("file_kind 仅支持 'expense' 或 'bank'")

    conn = get_connection(db_path)
    now_iso = _utc_now_iso()
    try:
        with conn:
            cur = conn.execute(
                """
                INSERT INTO import_templates (
                    template_name, file_kind, header_signature, mapping_json, header_row_index, created_at
                ) VALUES (?, ?, ?, ?, ?, ?);
                """,
                (
                    clean_name,
                    file_kind,
                    str(header_signature),
                    json.dumps(mapping, ensure_ascii=False),
                    int(header_row_index),
                    now_iso,
                ),
            )
            tpl_id = int(cur.lastrowid)
        return {
            "id": tpl_id,
            "template_name": clean_name,
            "file_kind": file_kind,
            "header_signature": str(header_signature),
            "mapping": dict(mapping),
            "header_row_index": int(header_row_index),
            "created_at": now_iso,
        }
    finally:
        conn.close()


def list_import_templates(
    db_path: str | Path,
    file_kind: str | None = None,
) -> list[dict[str, Any]]:
    """查询已保存的导入映射模板列表。"""
    conn = get_connection(db_path)
    try:
        if file_kind in ("expense", "bank"):
            rows = conn.execute(
                "SELECT * FROM import_templates WHERE file_kind = ? ORDER BY id DESC;",
                (file_kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM import_templates ORDER BY id DESC;"
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "template_name": str(r["template_name"]),
                "file_kind": str(r["file_kind"]),
                "header_signature": str(r["header_signature"]),
                "mapping": json.loads(r["mapping_json"]) if r["mapping_json"] else {},
                "header_row_index": int(r["header_row_index"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def find_import_template_by_signature(
    db_path: str | Path,
    file_kind: str,
    header_signature: str,
) -> dict[str, Any] | None:
    """按文件类型与表头签名查找最新匹配的导入模板。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            """
            SELECT * FROM import_templates
            WHERE file_kind = ? AND header_signature = ?
            ORDER BY id DESC
            LIMIT 1;
            """,
            (file_kind, str(header_signature)),
        ).fetchone()
        if row is None:
            return None
        return {
            "id": int(row["id"]),
            "template_name": str(row["template_name"]),
            "file_kind": str(row["file_kind"]),
            "header_signature": str(row["header_signature"]),
            "mapping": json.loads(row["mapping_json"]) if row["mapping_json"] else {},
            "header_row_index": int(row["header_row_index"]),
            "created_at": str(row["created_at"]),
        }
    finally:
        conn.close()


def save_batch_metadata(
    db_path: str | Path,
    batch_id: int,
    *,
    dirty_records: list[dict[str, Any]] | None = None,
    reversal_pairs: list[dict[str, Any]] | None = None,
    unmatched_reversals: list[dict[str, Any]] | None = None,
    skipped_procedures: list[dict[str, Any]] | None = None,
    audit_params: dict[str, Any] | None = None,
) -> None:
    """保存或增量更新批次元数据（剔除清单、红字冲销配对、跳过程序、审计参数）。"""
    conn = get_connection(db_path)
    now_iso = _utc_now_iso()
    try:
        with conn:
            existing = conn.execute(
                "SELECT * FROM batch_metadata WHERE batch_id = ? LIMIT 1",
                (batch_id,),
            ).fetchone()
            dirty_json = (
                serialize_details(dirty_records)
                if dirty_records is not None
                else (existing["dirty_records_json"] if existing else "[]")
            )
            pairs_json = (
                serialize_details(reversal_pairs)
                if reversal_pairs is not None
                else (existing["reversal_pairs_json"] if existing else "[]")
            )
            unmatched_json = (
                serialize_details(unmatched_reversals)
                if unmatched_reversals is not None
                else (existing["unmatched_reversals_json"] if existing else "[]")
            )
            skipped_json = (
                serialize_details(skipped_procedures)
                if skipped_procedures is not None
                else (existing["skipped_procedures_json"] if existing else "[]")
            )
            params_json = (
                serialize_details(audit_params)
                if audit_params is not None
                else (existing["audit_params_json"] if existing else "{}")
            )
            conn.execute(
                """
                INSERT INTO batch_metadata (
                    batch_id, dirty_records_json, reversal_pairs_json,
                    unmatched_reversals_json, skipped_procedures_json,
                    audit_params_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    dirty_records_json = excluded.dirty_records_json,
                    reversal_pairs_json = excluded.reversal_pairs_json,
                    unmatched_reversals_json = excluded.unmatched_reversals_json,
                    skipped_procedures_json = excluded.skipped_procedures_json,
                    audit_params_json = excluded.audit_params_json,
                    updated_at = excluded.updated_at
                """,
                (
                    batch_id,
                    dirty_json,
                    pairs_json,
                    unmatched_json,
                    skipped_json,
                    params_json,
                    now_iso,
                ),
            )
    finally:
        conn.close()


def get_batch_metadata(db_path: str | Path, batch_id: int) -> dict[str, Any]:
    """查询批次元数据；老批次尚无记录时安全返回空列表与空字典。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM batch_metadata WHERE batch_id = ? LIMIT 1",
            (batch_id,),
        ).fetchone()
        if row is None:
            return {
                "batch_id": batch_id,
                "dirty_records": [],
                "reversal_pairs": [],
                "unmatched_reversals": [],
                "skipped_procedures": [],
                "audit_params": {},
            }
        return {
            "batch_id": batch_id,
            "dirty_records": json.loads(row["dirty_records_json"] or "[]"),
            "reversal_pairs": json.loads(row["reversal_pairs_json"] or "[]"),
            "unmatched_reversals": json.loads(row["unmatched_reversals_json"] or "[]"),
            "skipped_procedures": json.loads(row["skipped_procedures_json"] or "[]"),
            "audit_params": json.loads(row["audit_params_json"] or "{}"),
        }
    finally:
        conn.close()


def save_batch_report(
    db_path: str | Path,
    batch_id: int,
    report_data: dict[str, Any],
) -> None:
    """持久化保存指定批次最新生成的专项内部审计报告 JSON。"""
    conn = get_connection(db_path)
    generated_at = str(report_data.get("generated_at") or _utc_now_iso())
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO batch_reports (batch_id, report_json, generated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    report_json = excluded.report_json,
                    generated_at = excluded.generated_at
                """,
                (batch_id, serialize_details(report_data), generated_at),
            )
    finally:
        conn.close()


def get_batch_report(db_path: str | Path, batch_id: int) -> dict[str, Any] | None:
    """读取已保存的批次专项内部审计报告，不存在则返回 None。"""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT report_json FROM batch_reports WHERE batch_id = ? LIMIT 1",
            (batch_id,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["report_json"])
    finally:
        conn.close()


def replace_batch_alerts(
    db_path: str | Path,
    batch_id: int,
    alerts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """在同一原子事务内重刷指定批次的告警记录，并清除旧版已生成报告。"""
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute("DELETE FROM audit_alerts WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM batch_reports WHERE batch_id = ?", (batch_id,))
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
        rows = conn.execute(
            """
            SELECT
                id, batch_id, rule_name, summary, details_json, created_at,
                review_status, reviewer, review_comment, reviewed_at
            FROM audit_alerts
            WHERE batch_id = ?
            ORDER BY id ASC
            """,
            (batch_id,),
        ).fetchall()
        return [_row_to_alert_dict(row) for row in rows]
    finally:
        conn.close()


def archive_batch(
    db_path: str | Path,
    batch_id: int,
    operator: str = "",
    reason: str = "",
) -> dict[str, Any] | None:
    """审计级软归档：标记批次为已归档并追加不可变留痕日志，原始底稿与流水 100% 保留可随时恢复。"""
    clean_op = str(operator or "").strip()
    clean_reason = str(reason or "").strip()
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT id, source_file FROM import_batches WHERE id = ? LIMIT 1",
                (batch_id,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE import_batches
                SET is_archived = 1,
                    archived_at = ?,
                    archived_by = ?,
                    archive_reason = ?
                WHERE id = ?
                """,
                (now_iso, clean_op, clean_reason, batch_id),
            )
            conn.execute(
                """
                INSERT INTO batch_audit_logs (
                    batch_id, source_file, action, operator, reason, created_at
                ) VALUES (?, ?, 'ARCHIVE', ?, ?, ?)
                """,
                (batch_id, str(row["source_file"]), clean_op, clean_reason, now_iso),
            )
            return {
                "batch_id": int(batch_id),
                "is_archived": True,
                "archived_at": now_iso,
                "archived_by": clean_op,
                "archive_reason": clean_reason,
            }
    finally:
        conn.close()


def restore_batch(
    db_path: str | Path,
    batch_id: int,
    operator: str = "",
    reason: str = "",
) -> dict[str, Any] | None:
    """从归档箱恢复历史审计批次并追加不可变留痕日志。"""
    clean_op = str(operator or "").strip()
    clean_reason = str(reason or "").strip()
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT id, source_file FROM import_batches WHERE id = ? LIMIT 1",
                (batch_id,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE import_batches
                SET is_archived = 0,
                    archived_at = '',
                    archived_by = '',
                    archive_reason = ''
                WHERE id = ?
                """,
                (batch_id,),
            )
            conn.execute(
                """
                INSERT INTO batch_audit_logs (
                    batch_id, source_file, action, operator, reason, created_at
                ) VALUES (?, ?, 'RESTORE', ?, ?, ?)
                """,
                (batch_id, str(row["source_file"]), clean_op, clean_reason, now_iso),
            )
            return {
                "batch_id": int(batch_id),
                "is_archived": False,
                "archived_at": "",
                "archived_by": "",
                "archive_reason": "",
            }
    finally:
        conn.close()


def list_batch_audit_logs(
    db_path: str | Path,
    batch_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """查询只追加的批次生命周期留痕日志（IMPORT / ARCHIVE / RESTORE / DELETE）。"""
    safe_limit = max(1, min(int(limit), 500))
    conn = get_connection(db_path)
    try:
        if batch_id is not None:
            rows = conn.execute(
                """
                SELECT id, batch_id, source_file, action, operator, reason, created_at
                FROM batch_audit_logs
                WHERE batch_id = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (int(batch_id), safe_limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, batch_id, source_file, action, operator, reason, created_at
                FROM batch_audit_logs
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "batch_id": int(r["batch_id"]),
                "source_file": str(r["source_file"] or ""),
                "action": str(r["action"]),
                "operator": str(r["operator"] or ""),
                "reason": str(r["reason"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def delete_batch(db_path: str | Path, batch_id: int) -> bool:
    """按外键依赖顺序原子删除指定批次及其全部关联记录，并在只追加日志中保留删除痕迹。"""
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            row = conn.execute(
                "SELECT id, source_file FROM import_batches WHERE id = ? LIMIT 1",
                (batch_id,),
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                """
                INSERT INTO batch_audit_logs (
                    batch_id, source_file, action, operator, reason, created_at
                ) VALUES (?, ?, 'DELETE', '', '物理删除批次', ?)
                """,
                (batch_id, str(row["source_file"]), now_iso),
            )
            conn.execute("DELETE FROM reconciliation_results WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM bank_statements WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM audit_alerts WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM expenses WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM batch_reports WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM batch_metadata WHERE batch_id = ?", (batch_id,))
            conn.execute("DELETE FROM import_batches WHERE id = ?", (batch_id,))
            return True
    finally:
        conn.close()


# ==============================================================================
# v4.3 企业规则配置（分科目审批线 / 长期白名单 / 自定义敏感词）与只追加复核留痕
# ==============================================================================


def list_category_thresholds(db_path: str | Path) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            "SELECT category, threshold_cents, updated_at FROM category_thresholds ORDER BY category ASC"
        ).fetchall()
        return [
            {
                "category": str(r["category"]),
                "threshold_cents": int(r["threshold_cents"]),
                "threshold": cents_to_yuan(int(r["threshold_cents"])),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_category_threshold_map(db_path: str | Path) -> dict[str, Decimal]:
    return {item["category"]: item["threshold"] for item in list_category_thresholds(db_path)}


def upsert_category_threshold(
    db_path: str | Path,
    category: str,
    threshold_yuan: Decimal,
) -> dict[str, Any]:
    clean_cat = str(category or "").strip()
    if not clean_cat:
        raise ValueError("费用类别名称不能为空")
    cents = yuan_to_cents(threshold_yuan)
    if cents <= 0:
        raise ValueError("审批权限线必须大于 0")
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO category_thresholds (category, threshold_cents, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(category) DO UPDATE SET
                    threshold_cents = excluded.threshold_cents,
                    updated_at = excluded.updated_at
                """,
                (clean_cat, cents, now_iso),
            )
        return {
            "category": clean_cat,
            "threshold_cents": cents,
            "threshold": cents_to_yuan(cents),
            "updated_at": now_iso,
        }
    finally:
        conn.close()


def delete_category_threshold(db_path: str | Path, category: str) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM category_thresholds WHERE category = ?",
                (str(category or "").strip(),),
            )
            return cur.rowcount > 0
    finally:
        conn.close()


def list_vendor_whitelist(db_path: str | Path) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, vendor_name, normalized_vendor, reason, added_by, created_at
            FROM vendor_whitelist
            ORDER BY id DESC
            """
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "vendor_name": str(r["vendor_name"]),
                "normalized_vendor": str(r["normalized_vendor"]),
                "reason": str(r["reason"] or ""),
                "added_by": str(r["added_by"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def get_whitelisted_normalized_set(db_path: str | Path) -> set[str]:
    items = list_vendor_whitelist(db_path)
    result: set[str] = set()
    for it in items:
        if it["normalized_vendor"]:
            result.add(it["normalized_vendor"].lower())
        if it["vendor_name"]:
            result.add(it["vendor_name"].strip().lower())
    return result


def add_vendor_whitelist(
    db_path: str | Path,
    vendor_name: str,
    reason: str = "",
    added_by: str = "",
) -> dict[str, Any]:
    clean_name = str(vendor_name or "").strip()
    if not clean_name:
        raise ValueError("往来单位名称不能为空")
    norm_v = (normalize_vendor_name(clean_name) or clean_name).strip().lower()
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO vendor_whitelist (
                    vendor_name, normalized_vendor, reason, added_by, created_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(vendor_name) DO UPDATE SET
                    normalized_vendor = excluded.normalized_vendor,
                    reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE vendor_whitelist.reason END,
                    added_by = CASE WHEN excluded.added_by != '' THEN excluded.added_by ELSE vendor_whitelist.added_by END
                """,
                (clean_name, norm_v, str(reason or "").strip(), str(added_by or "").strip(), now_iso),
            )
            row = conn.execute(
                """
                SELECT id, vendor_name, normalized_vendor, reason, added_by, created_at
                FROM vendor_whitelist
                WHERE vendor_name = ?
                LIMIT 1
                """,
                (clean_name,),
            ).fetchone()
        return {
            "id": int(row["id"]),
            "vendor_name": str(row["vendor_name"]),
            "normalized_vendor": str(row["normalized_vendor"]),
            "reason": str(row["reason"] or ""),
            "added_by": str(row["added_by"] or ""),
            "created_at": str(row["created_at"]),
        }
    finally:
        conn.close()


def delete_vendor_whitelist(db_path: str | Path, entry_id: int) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM vendor_whitelist WHERE id = ?", (int(entry_id),))
            return cur.rowcount > 0
    finally:
        conn.close()


def list_custom_keywords(db_path: str | Path) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, keyword, risk_level, note, created_at
            FROM custom_keywords
            ORDER BY id DESC
            """
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "keyword": str(r["keyword"]),
                "risk_level": str(r["risk_level"] or "中风险"),
                "note": str(r["note"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def add_custom_keyword(
    db_path: str | Path,
    keyword: str,
    risk_level: str = "中风险",
    note: str = "",
) -> dict[str, Any]:
    clean_kw = str(keyword or "").strip()
    if not clean_kw:
        raise ValueError("敏感关键词不能为空")
    level = "高风险" if str(risk_level).strip() == "高风险" else "中风险"
    now_iso = _utc_now_iso()
    conn = get_connection(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO custom_keywords (keyword, risk_level, note, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(keyword) DO UPDATE SET
                    risk_level = excluded.risk_level,
                    note = excluded.note
                """,
                (clean_kw, level, str(note or "").strip(), now_iso),
            )
            row = conn.execute(
                "SELECT id, keyword, risk_level, note, created_at FROM custom_keywords WHERE keyword = ? LIMIT 1",
                (clean_kw,),
            ).fetchone()
        return {
            "id": int(row["id"]),
            "keyword": str(row["keyword"]),
            "risk_level": str(row["risk_level"]),
            "note": str(row["note"] or ""),
            "created_at": str(row["created_at"]),
        }
    finally:
        conn.close()


def delete_custom_keyword(db_path: str | Path, keyword_id: int) -> bool:
    conn = get_connection(db_path)
    try:
        with conn:
            cur = conn.execute("DELETE FROM custom_keywords WHERE id = ?", (int(keyword_id),))
            return cur.rowcount > 0
    finally:
        conn.close()


def get_alert_review_logs(db_path: str | Path, alert_id: int) -> list[dict[str, Any]]:
    """只读查询指定疑点的不可变复核留痕轨迹（按时间正序）。"""
    conn = get_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, alert_id, batch_id, voucher_id, old_status, new_status,
                   reviewer, comment, created_at
            FROM review_logs
            WHERE alert_id = ?
            ORDER BY id ASC
            """,
            (int(alert_id),),
        ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "alert_id": int(r["alert_id"]) if r["alert_id"] is not None else None,
                "batch_id": int(r["batch_id"]),
                "voucher_id": str(r["voucher_id"] or ""),
                "old_status": str(r["old_status"]),
                "new_status": str(r["new_status"]),
                "reviewer": str(r["reviewer"] or ""),
                "comment": str(r["comment"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def _extract_vendors_from_alert_details(details: dict[str, Any]) -> list[str]:
    vendors: list[str] = []
    if isinstance(details.get("vendors_involved"), list):
        vendors.extend(str(v) for v in details["vendors_involved"] if v)
    if details.get("vendor"):
        vendors.append(str(details["vendor"]))
    fp = details.get("fingerprint")
    if isinstance(fp, dict) and fp.get("vendor"):
        vendors.append(str(fp["vendor"]))
    grp = details.get("group")
    if isinstance(grp, dict):
        if grp.get("vendor"):
            vendors.append(str(grp["vendor"]))
        if isinstance(grp.get("vendors_involved"), list):
            vendors.extend(str(v) for v in grp["vendors_involved"] if v)
    return list(dict.fromkeys(v.strip() for v in vendors if v and v.strip()))


def get_vendor_history(
    db_path: str | Path,
    vendor_name: str,
    exclude_batch_id: int | None = None,
) -> dict[str, Any]:
    """按规范化往来单位名统计非当前历史批次中“确认为发现”的次数与批次数。"""
    clean_name = str(vendor_name or "").strip()
    norm_target = (normalize_vendor_name(clean_name) or clean_name).strip().lower()
    if not norm_target:
        return {
            "vendor_name": clean_name,
            "normalized_vendor": "",
            "prior_confirmed_count": 0,
            "prior_batch_count": 0,
            "latest_batch_id": None,
        }

    conn = get_connection(db_path)
    try:
        if exclude_batch_id is not None:
            rows = conn.execute(
                """
                SELECT batch_id, details_json
                FROM audit_alerts
                WHERE review_status = 'CONFIRMED' AND batch_id != ?
                ORDER BY batch_id DESC, id DESC
                """,
                (int(exclude_batch_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT batch_id, details_json
                FROM audit_alerts
                WHERE review_status = 'CONFIRMED'
                ORDER BY batch_id DESC, id DESC
                """
            ).fetchall()

        matched_count = 0
        matched_batches: list[int] = []
        for r in rows:
            try:
                details = json.loads(r["details_json"] or "{}")
            except ValueError:
                continue
            alert_vendors = _extract_vendors_from_alert_details(details)
            hit = False
            for av in alert_vendors:
                norm_av = (normalize_vendor_name(av) or av).strip().lower()
                if norm_av == norm_target or av.strip().lower() == clean_name.lower():
                    hit = True
                    break
            if hit:
                matched_count += 1
                bid = int(r["batch_id"])
                if bid not in matched_batches:
                    matched_batches.append(bid)

        return {
            "vendor_name": clean_name,
            "normalized_vendor": norm_target,
            "prior_confirmed_count": matched_count,
            "prior_batch_count": len(matched_batches),
            "latest_batch_id": max(matched_batches) if matched_batches else None,
        }
    finally:
        conn.close()


def get_vendor_history_batch(
    db_path: str | Path,
    vendor_names: list[str],
    exclude_batch_id: int | None = None,
) -> dict[str, dict[str, Any]]:
    """批量查询多个往来单位的历史“确认为发现”统计（仅 1 次 SQL 查询，彻底消除 N+1 全表扫描）。"""
    clean_targets: dict[str, tuple[str, str]] = {}
    for raw in vendor_names:
        c = str(raw or "").strip()
        if not c:
            continue
        key = c.lower()
        if key not in clean_targets:
            norm = (normalize_vendor_name(c) or c).strip().lower()
            clean_targets[key] = (c, norm)

    if not clean_targets:
        return {}

    counts: dict[str, int] = {k: 0 for k in clean_targets}
    batches_by_key: dict[str, set[int]] = {k: set() for k in clean_targets}
    norm_to_keys: dict[str, list[str]] = {}
    for k, (_, norm) in clean_targets.items():
        norm_to_keys.setdefault(norm, []).append(k)
        norm_to_keys.setdefault(k, []).append(k)

    conn = get_connection(db_path)
    try:
        if exclude_batch_id is not None:
            rows = conn.execute(
                """
                SELECT batch_id, details_json
                FROM audit_alerts
                WHERE review_status = 'CONFIRMED' AND batch_id != ?
                """,
                (int(exclude_batch_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT batch_id, details_json
                FROM audit_alerts
                WHERE review_status = 'CONFIRMED'
                """
            ).fetchall()

        for r in rows:
            try:
                details = json.loads(r["details_json"] or "{}")
            except ValueError:
                continue
            bid = int(r["batch_id"])
            matched_keys: set[str] = set()
            for av in _extract_vendors_from_alert_details(details):
                low_av = av.strip().lower()
                norm_av = (normalize_vendor_name(av) or av).strip().lower()
                for mk in norm_to_keys.get(norm_av, ()):
                    matched_keys.add(mk)
                for mk in norm_to_keys.get(low_av, ()):
                    matched_keys.add(mk)
            for mk in matched_keys:
                counts[mk] += 1
                batches_by_key[mk].add(bid)

        return {
            key: {
                "vendor_name": clean_name,
                "normalized_vendor": norm,
                "prior_confirmed_count": counts[key],
                "prior_batch_count": len(batches_by_key[key]),
                "latest_batch_id": max(batches_by_key[key]) if batches_by_key[key] else None,
            }
            for key, (clean_name, norm) in clean_targets.items()
        }
    finally:
        conn.close()
