"""v4.4 会计实务真实性与审计治理离线测试套件。

覆盖 4 大核心升级：
1. 一证多行分录（1 voucher_id -> N expense rows）跨 reporter / audit_report_builder / workpaper / exporter 精确汇总不覆盖；
2. 增值税价税合计银企对账（1%/3%/6%/9%/13% 税率识别、±1 分进位容差、非标准税率仍报差异、双边试算恒等式与持久化）；
3. 审计级软归档、归档箱恢复、只追加 batch_audit_logs、老库无损迁移与 SQLite WAL 并发模式；
4. 向后兼容性验证（默认关闭税率匹配与默认仅返回在用批次，不破坏既有接口契约）。
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import app, get_db_path
from src.audit_report_builder import build_structured_audit_report
from src.exporter import _collect_rows_by_department
from src.reconciler import reconcile_ledger_and_bank
from src.reporter import _build_executive_summary
from src.storage import get_connection, init_db
from src.workpaper import _compute_dedup_risk_amount


def _make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    db_path = tmp_path / "v44_test.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    return TestClient(app), db_path


def test_multiline_voucher_aggregation_across_all_backend_modules() -> None:
    """同一记账凭证号含 3 条分录时，严禁被 dict[vid] 静默覆盖，且同分录多告警必须精确去重。"""
    expenses = [
        {
            "row_number": 2,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-05",
            "department": "销售部",
            "category": "办公用品",
            "vendor": "晨光文具",
            "amount": Decimal("1200.00"),
            "amount_cents": 120000,
            "note": "无票采购办公用品",
        },
        {
            "row_number": 3,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-07",
            "department": "市场部",
            "category": "业务招待费",
            "vendor": "翠园酒家",
            "amount": Decimal("3800.00"),
            "amount_cents": 380000,
            "note": "无票客户晚宴",
        },
        {
            "row_number": 4,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-05",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "华住酒店",
            "amount": Decimal("900.00"),
            "amount_cents": 90000,
            "note": "正常出差住宿",
        },
    ]
    # 第 2 行命中 1 条规则；第 3 行命中 2 条规则（验证同分录不重复累加）；第 4 行正常无告警
    alerts = [
        {
            "id": 1,
            "rule_name": "keyword_red_flags",
            "summary": "第 2 行含敏感词：无票",
            "review_status": "PENDING",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 2,
                "amount": "1200.00",
                "department": "销售部",
                "vendor": "晨光文具",
                "matched_keywords": ["无票"],
            },
        },
        {
            "id": 2,
            "rule_name": "keyword_red_flags",
            "summary": "第 3 行含敏感词：无票",
            "review_status": "PENDING",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 3,
                "amount": "3800.00",
                "department": "市场部",
                "vendor": "翠园酒家",
                "matched_keywords": ["无票"],
            },
        },
        {
            "id": 3,
            "rule_name": "timing_anomalies",
            "summary": "第 3 行周六非工作日入账",
            "review_status": "CONFIRMED",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 3,
                "amount": "3800.00",
                "department": "市场部",
                "vendor": "翠园酒家",
            },
        },
    ]
    dept_summary = [
        {"department": "销售部", "expense_count": 2, "total_amount": Decimal("2100.00")},
        {"department": "市场部", "expense_count": 1, "total_amount": Decimal("3800.00")},
    ]

    # 1. workpaper 去重涉险金额必须精确为 1200 + 3800 = 5000.00
    assert _compute_dedup_risk_amount(alerts, expenses) == Decimal("5000.00")

    # 2. reporter 汇总金额与各部门风险归集必须准确反映销售部 1200 与市场部 3800
    exec_sum = _build_executive_summary(dept_summary, alerts, expenses=expenses)
    assert exec_sum["legal_total_amount"] == "5900.00"
    assert exec_sum["dedup_risk_amount"] == "5000.00"
    dept_risk_map = {d["department"]: d["risk_amount"] for d in exec_sum["top_risk_departments"]}
    assert dept_risk_map == {"市场部": "3800.00", "销售部": "1200.00"}

    # 3. audit_report_builder 结构化骨架去重风险金额同样精确为 5000.00
    structured = build_structured_audit_report(
        batch_info={"id": 1, "source_file": "multi.xlsx", "total_rows": 3, "clean_rows": 3, "dirty_rows": 0},
        summary=dept_summary,
        alerts=alerts,
        expenses=expenses,
    )
    assert structured["executive_summary"]["dedup_risk_amount"] == "5000.00"

    # 4. exporter 按部门导出问询单：销售部保留第 2 行，市场部保留第 3 行且合并 2 条关注点
    by_dept = _collect_rows_by_department(alerts, expenses)
    assert set(by_dept.keys()) == {"销售部", "市场部"}
    assert len(by_dept["销售部"]) == 1
    assert by_dept["销售部"][0]["row_number"] == 2
    assert by_dept["销售部"][0]["amount"] == Decimal("1200.00")
    assert len(by_dept["市场部"]) == 1
    assert by_dept["市场部"][0]["row_number"] == 3
    assert by_dept["市场部"][0]["amount"] == Decimal("3800.00")
    assert len(by_dept["市场部"][0]["concerns"]) == 2
    assert by_dept["市场部"][0]["review_status"] == "CONFIRMED"


def test_vat_tax_inclusive_reconciliation_logic_and_backward_compat() -> None:
    """验证不含税账面 vs 含税银行实付（13%/6%/9%）匹配、非标准税率拦截及默认向后兼容。"""
    expenses = [
        {
            "id": 1,
            "row_number": 2,
            "voucher_id": "V-VAT-13",
            "expense_date": "2026-03-10",
            "department": "研发部",
            "vendor": "神州数码有限公司",
            "amount": Decimal("10000.00"),
            "amount_cents": 1000000,
        },
        {
            "id": 2,
            "row_number": 3,
            "voucher_id": "V-VAT-06",
            "expense_date": "2026-03-11",
            "department": "研发部",
            "vendor": "阿里云计算",
            "amount": Decimal("943.40"),  # 1000 / 1.06 四舍五入含进位校验
            "amount_cents": 94340,
        },
        {
            "id": 3,
            "row_number": 4,
            "voucher_id": "V-VAT-09",
            "expense_date": "2026-03-12",
            "department": "行政部",
            "vendor": "顺丰速运",
            "amount": Decimal("2000.00"),  # 无凭证号，走第 3.5 轮往来单位+日期容差 9% 匹配
            "amount_cents": 200000,
        },
        {
            "id": 4,
            "row_number": 5,
            "voucher_id": "V-BAD",
            "expense_date": "2026-03-13",
            "department": "销售部",
            "vendor": "异常商户",
            "amount": Decimal("1000.00"),
            "amount_cents": 100000,
        },
    ]
    bank_txs = [
        {
            "id": 101,
            "row_number": 2,
            "bank_tx_id": "BK-1",
            "tx_date": "2026-03-10",
            "counterparty": "神州数码有限公司",
            "amount": Decimal("11300.00"),  # 13% VAT
            "amount_cents": 1130000,
            "ref_voucher_id": "V-VAT-13",
        },
        {
            "id": 102,
            "row_number": 3,
            "bank_tx_id": "BK-2",
            "tx_date": "2026-03-11",
            "counterparty": "阿里云计算",
            "amount": Decimal("1000.00"),  # 6% VAT
            "amount_cents": 100000,
            "ref_voucher_id": "V-VAT-06",
        },
        {
            "id": 103,
            "row_number": 4,
            "bank_tx_id": "BK-3",
            "tx_date": "2026-03-14",  # 相差 2 天
            "counterparty": "顺丰速运",
            "amount": Decimal("2180.00"),  # 9% VAT
            "amount_cents": 218000,
            "ref_voucher_id": "",
        },
        {
            "id": 104,
            "row_number": 5,
            "bank_tx_id": "BK-4",
            "tx_date": "2026-03-13",
            "counterparty": "异常商户",
            "amount": Decimal("1075.00"),  # 7.5% 非法定增值税率，必须报 AMOUNT_MISMATCH
            "amount_cents": 107500,
            "ref_voucher_id": "V-BAD",
        },
    ]

    # 1. 默认关闭税率匹配 -> 100% 保持旧版行为
    res_off = reconcile_ledger_and_bank(expenses, bank_txs)
    assert res_off["summary"]["is_balanced"] is True
    assert res_off["summary"]["tax_adjusted_count"] == 0
    assert res_off["summary"]["matched_count"] == 0
    assert res_off["summary"]["mismatch_count"] == 3
    assert res_off["summary"]["book_only_count"] == 1
    assert res_off["summary"]["bank_only_count"] == 1

    # 2. 开启增值税价税合计匹配 -> 3 笔税率匹配成功，1 笔非法税率保持 AMOUNT_MISMATCH，双边恒等式平衡
    res_on = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        enable_tax_rate_matching=True,
    )
    assert res_on["summary"]["is_balanced"] is True
    assert res_on["summary"]["tax_adjusted_count"] == 3
    assert res_on["summary"]["fee_adjusted_count"] == 0
    assert res_on["summary"]["matched_count"] == 3
    assert res_on["summary"]["mismatch_count"] == 1
    assert res_on["summary"]["book_only_count"] == 0
    assert res_on["summary"]["bank_only_count"] == 0

    by_vid = {it["voucher_id"]: it for it in res_on["items"]}
    assert by_vid["V-VAT-13"]["match_status"] == "MATCHED"
    assert "增值税 13%" in by_vid["V-VAT-13"]["match_note"]
    assert by_vid["V-VAT-06"]["match_status"] == "MATCHED"
    assert "增值税 6%" in by_vid["V-VAT-06"]["match_note"]
    assert by_vid["V-VAT-09"]["match_status"] == "MATCHED"
    assert "增值税 9%" in by_vid["V-VAT-09"]["match_note"]
    assert by_vid["V-BAD"]["match_status"] == "AMOUNT_MISMATCH"


def test_vat_reconciliation_api_persistence(tmp_path: Path) -> None:
    """验证 API 层开启 enable_tax_rate_matching 落库后再读取，tax_adjusted_count 与试算平衡完全一致。"""
    client, _ = _make_client(tmp_path)
    try:
        exp_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-T1,2026-03-10,研发部,设备采购,戴尔中国,10000.00,不含税服务器采购\n"
            "V-T2,2026-03-12,研发部,云服务费,腾讯云,1000.00,不含税云服务\n"
        ).encode("utf-8-sig")
        up = client.post(
            "/api/v1/audit/upload",
            files={"file": ("exp.csv", exp_csv, "text/csv")},
        )
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        bank_csv = (
            "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo\n"
            "BK-T1,2026-03-10,戴尔中国,11300.00,V-T1,含13%增值税付款\n"
            "BK-T2,2026-03-13,腾讯云,1060.00,,含6%增值税付款\n"
        ).encode("utf-8-sig")
        rec = client.post(
            f"/api/v1/batches/{batch_id}/reconcile?enable_tax_rate_matching=true",
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        )
        assert rec.status_code == 200
        body = rec.json()
        assert body["summary"]["matched_count"] == 2
        assert body["summary"]["tax_adjusted_count"] == 2
        assert body["summary"]["fee_adjusted_count"] == 0
        assert body["summary"]["is_balanced"] is True

        # 重新从 SQLite 读取验证落库统计准确
        fetched = client.get(f"/api/v1/batches/{batch_id}/reconciliation")
        assert fetched.status_code == 200
        f_body = fetched.json()
        assert f_body["summary"]["tax_adjusted_count"] == 2
        assert f_body["summary"]["fee_adjusted_count"] == 0
        assert f_body["summary"]["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()


def test_sqlite_wal_mode_and_legacy_db_soft_archive_migration(tmp_path: Path) -> None:
    """验证 SQLite WAL 并发模式自动生效，且老库无损迁移新增软归档字段。"""
    db_path = tmp_path / "legacy_v43.db"
    # 模拟 v4.3 之前的老库 import_batches（不含 is_archived 等 4 列）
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

    # 调用 init_db 执行幂等迁移
    init_db(db_path)

    conn = get_connection(db_path)
    try:
        journal_mode = str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower()
        assert journal_mode == "wal"
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(import_batches);").fetchall()}
        assert {"is_archived", "archived_at", "archived_by", "archive_reason"}.issubset(cols)
        old_row = conn.execute("SELECT * FROM import_batches WHERE id = 1").fetchone()
        assert old_row is not None
        assert old_row["source_file"] == "old_batch.csv"
        assert int(old_row["is_archived"]) == 0
    finally:
        conn.close()


def test_soft_archive_restore_and_immutable_batch_audit_logs(tmp_path: Path) -> None:
    """验证软归档隐藏日常列表、include_archived 可见、恢复完整无损及只追加操作留痕。"""
    client, _ = _make_client(tmp_path)
    try:
        exp_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-A1,2026-03-02,财务部,办公用品,得力文具,600.00,常规办公采购\n"
        ).encode("utf-8-sig")
        up = client.post(
            "/api/v1/audit/upload",
            files={"file": ("archive_case.csv", exp_csv, "text/csv")},
        )
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        # 1. 初始可见
        active_list = client.get("/api/v1/batches").json()["batches"]
        assert [b["id"] for b in active_list] == [batch_id]
        assert active_list[0]["is_archived"] is False

        # 2. 软归档
        arch = client.post(
            f"/api/v1/batches/{batch_id}/archive",
            json={"operator": "王审", "reason": "一季度专项审计结项"},
        )
        assert arch.status_code == 200
        assert arch.json()["is_archived"] is True
        assert arch.json()["archived_by"] == "王审"
        assert arch.json()["archive_reason"] == "一季度专项审计结项"

        # 3. 默认在用列表不再显示，但 include_archived=true 可见，且底层明细仍完整可查
        assert client.get("/api/v1/batches").json()["batches"] == []
        all_list = client.get("/api/v1/batches?include_archived=true").json()["batches"]
        assert len(all_list) == 1
        assert all_list[0]["is_archived"] is True
        assert all_list[0]["archive_reason"] == "一季度专项审计结项"
        assert client.get(f"/api/v1/batches/{batch_id}/expenses").json()["expense_count"] == 1

        # 4. 从归档箱恢复
        rest = client.post(
            f"/api/v1/batches/{batch_id}/restore",
            json={"operator": "王审", "reason": "复核补充底稿"},
        )
        assert rest.status_code == 200
        assert rest.json()["is_archived"] is False
        restored_active = client.get("/api/v1/batches").json()["batches"]
        assert [b["id"] for b in restored_active] == [batch_id]
        assert restored_active[0]["is_archived"] is False

        # 5. 只追加操作留痕完整记录 IMPORT -> ARCHIVE -> RESTORE
        logs = client.get(f"/api/v1/batches/{batch_id}/audit-logs").json()["logs"]
        actions = [lg["action"] for lg in logs]
        assert actions == ["IMPORT", "ARCHIVE", "RESTORE"]
        assert logs[1]["operator"] == "王审"
        assert logs[1]["reason"] == "一季度专项审计结项"
        assert logs[2]["reason"] == "复核补充底稿"

        # 6. 传统物理删除接口保持 100% 向后兼容，且仍会在不可变日志表保留 DELETE 痕迹
        deleted = client.delete(f"/api/v1/batches/{batch_id}")
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        after_del_logs = client.get(f"/api/v1/batches/{batch_id}/audit-logs").json()["logs"]
        assert [lg["action"] for lg in after_del_logs] == ["IMPORT", "ARCHIVE", "RESTORE", "DELETE"]
    finally:
        app.dependency_overrides.clear()
