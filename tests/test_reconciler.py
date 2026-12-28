"""银企多层交叉核销测试套件（1 对 1、手续费容差、VAT 价税合计、N 对 1、1 对 N、一证多行与附言提取）。"""

from __future__ import annotations

import sqlite3
import time
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v20_baseline, evaluate_v33_full
from src.api import app, get_db_path
from src.reconciler import (
    _clean_bank_raw_rows,
    _extract_ref_voucher_from_memo,
    parse_bank_statements_csv,
    reconcile_ledger_and_bank,
)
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
    memo: str = "测试银行流水",
    tx_id: int | None = None,
) -> dict:
    dec = Decimal(amount)
    rec = {
        "row_number": row_number,
        "bank_tx_id": bank_tx_id,
        "tx_date": tx_date,
        "counterparty": counterparty,
        "amount": dec,
        "amount_cents": int(dec * 100),
        "ref_voucher_id": ref_voucher_id,
        "memo": memo,
    }
    if tx_id is not None:
        rec["id"] = tx_id
    return rec


def test_exact_voucher_match_and_amount_mismatch_to_cents() -> None:
    """凭证号精准匹配（MATCHED）与金额不符（AMOUNT_MISMATCH）精确到分。"""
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
    """T+2 清算延迟在 date_tolerance_days=3 下匹配成功，在 1 下不匹配。"""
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
    """1 对 1 核销防线：2 笔重复报销面对 1 笔银行付款，仅匹配 1 笔，另 1 笔落入 BOOK_ONLY。"""
    expenses = [
        _make_expense("V-DUP-1", "2026-03-01", "顺丰速运", "200.00", row_number=2),
        _make_expense("V-DUP-2", "2026-03-01", "顺丰速运", "200.00", row_number=3),
    ]
    bank_txs = [_make_bank_tx("B-ONLY-1", "2026-03-02", "顺丰速运", "200.00", ref_voucher_id="", row_number=2)]

    result = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    summary = result["summary"]
    assert summary["matched_count"] == 1
    assert summary["book_only_count"] == 1
    assert summary["book_only_amount"] == Decimal("200.00")
    assert summary["bank_only_count"] == 0
    assert summary["is_balanced"] is True


def test_bank_only_and_accounting_identity(tmp_path: Path) -> None:
    """有银无账（BANK_ONLY）检出、银行 CSV 脏行容错隔离及恒等式校验。"""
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
    """SQLite 落库、外键约束、原生 LEFT JOIN 还原与同批次幂等覆盖重跑。"""
    db_path = tmp_path / "recon_test.db"
    init_db(db_path)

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

    clean_expenses = [
        _make_expense("V201", "2026-01-10", "得力办公", "199.99", row_number=2, department="行政部"),
        _make_expense("V202", "2026-01-11", "顺丰速运", "88.00", row_number=3, department="运营部"),
    ]
    batch_id = save_audit_run(db_path, "test.csv", clean_expenses, [], [])
    db_expenses = get_batch_expenses(db_path, batch_id)
    assert len(db_expenses) == 2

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

    save_bank_reconciliation(db_path, batch_id, bank_txs, recon["items"])
    loaded_again = get_bank_reconciliation(db_path, batch_id)
    assert loaded_again is not None
    assert len(loaded_again["items"]) == 3


def test_fastapi_reconciliation_endpoints(tmp_path: Path) -> None:
    """FastAPI 对账上传（200）、查询（200）、非法参数/文件（400）与 404 防御。"""
    db_path = tmp_path / "api_recon.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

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

        assert client.get(f"/api/v1/batches/{batch_id}/reconciliation").status_code == 404
        assert client.get("/api/v1/batches/999999/reconciliation").status_code == 404

        bank_csv = "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "B301,2026-02-01,携程商旅,1000.00,V301,精准付款",
                "B302,2026-02-04,得力办公,250.00,,T+2清算",
            ]
        ).encode("utf-8-sig")

        assert (
            client.post(
                f"/api/v1/batches/{batch_id}/reconcile",
                params={"date_tolerance_days": 20},
                files={"file": ("bank.csv", bank_csv, "text/csv")},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/batches/{batch_id}/reconcile",
                files={"file": ("bank.txt", bank_csv, "text/plain")},
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/batches/999999/reconcile",
                files={"file": ("bank.csv", bank_csv, "text/csv")},
            ).status_code
            == 404
        )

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

        ok_get = client.get(f"/api/v1/batches/{batch_id}/reconciliation")
        assert ok_get.status_code == 200
        assert ok_get.json()["summary"]["matched_count"] == 2
    finally:
        app.dependency_overrides.clear()


def test_n_to_1_consolidated_payment_and_backward_compat() -> None:
    """3 笔报销（1200 + 850 + 450）匹配 1 笔 2500 元银行付款；关闭时保持旧行为。"""
    expenses = [
        _make_expense("V1", "2026-01-10", "得力办公", "1200.00", row_number=2, department="运营部"),
        _make_expense("V2", "2026-01-10", "得力办公", "850.00", row_number=3, department="运营部"),
        _make_expense("V3", "2026-01-11", "得力办公", "450.00", row_number=4, department="运营部"),
    ]
    bank_txs = [_make_bank_tx("B1", "2026-01-12", "得力办公", "2500.00", ref_voucher_id="", row_number=2)]

    old_res = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    assert old_res["summary"]["matched_count"] == 0
    assert old_res["summary"]["book_only_count"] == 3
    assert old_res["summary"]["bank_only_count"] == 1
    assert old_res["summary"]["is_balanced"] is True

    new_res = reconcile_ledger_and_bank(
        expenses, bank_txs, date_tolerance_days=3, enable_consolidated_matching=True
    )
    assert new_res["summary"]["matched_count"] == 3
    assert new_res["summary"]["book_only_count"] == 0
    assert new_res["summary"]["bank_only_count"] == 0
    assert new_res["summary"]["consolidated_group_count"] == 1
    assert new_res["summary"]["is_balanced"] is True
    assert sum(it["bank_amount_cents"] for it in new_res["items"]) == 250000


def test_single_bank_payment_cannot_be_double_consumed() -> None:
    """防重复消费防线：1 笔 2500 元银行付款绝不能被两组不同报销重复核销。"""
    expenses = [
        _make_expense("A1", "2026-02-01", "顺丰速运", "1500.00", row_number=2),
        _make_expense("A2", "2026-02-01", "顺丰速运", "1000.00", row_number=3),
        _make_expense("B1", "2026-02-02", "顺丰速运", "1300.00", row_number=4),
        _make_expense("B2", "2026-02-02", "顺丰速运", "1200.00", row_number=5),
    ]
    bank_txs = [_make_bank_tx("BNK1", "2026-02-02", "顺丰速运", "2500.00", ref_voucher_id="", row_number=2)]

    res = reconcile_ledger_and_bank(
        expenses, bank_txs, date_tolerance_days=3, enable_consolidated_matching=True
    )
    assert res["summary"]["matched_count"] == 2
    assert res["summary"]["book_only_count"] == 2
    assert res["summary"]["bank_only_count"] == 0
    assert res["summary"]["consolidated_group_count"] == 1
    assert res["summary"]["is_balanced"] is True


def test_bank_fee_tolerance_accepts_2_yuan_and_rejects_80_yuan() -> None:
    """2.00 元手续费尾差在 500 分容差下核销为 MATCHED，80.00 元真实差错仍拦截为 AMOUNT_MISMATCH。"""
    expenses = [
        _make_expense("VF1", "2026-01-15", "齐心办公", "300.00", row_number=2),
        _make_expense("VF2", "2026-01-16", "齐心办公", "500.00", row_number=3),
    ]
    bank_txs = [
        _make_bank_tx("BF1", "2026-01-16", "齐心办公", "302.00", ref_voucher_id="VF1", row_number=2),
        _make_bank_tx("BF2", "2026-01-17", "齐心办公", "580.00", ref_voucher_id="VF2", row_number=3),
    ]

    res = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3, fee_tolerance_cents=500)
    by_vid = {it["voucher_id"]: it for it in res["items"]}

    assert by_vid["VF1"]["match_status"] == "MATCHED"
    assert "手续费尾差" in by_vid["VF1"]["match_note"]
    assert by_vid["VF2"]["match_status"] == "AMOUNT_MISMATCH"
    assert res["summary"]["fee_adjusted_count"] == 1
    assert res["summary"]["is_balanced"] is True


def test_subset_sum_combinatorial_explosion_protection() -> None:
    """组合爆炸性能保护：同往来单位 30 笔未匹配报销下剪枝搜索快速完成不卡死。"""
    expenses = [
        _make_expense(f"E{i}", "2026-03-01", "高频供应商", f"{100 + i * 13}.00", row_number=i + 2)
        for i in range(30)
    ]
    bank_txs = [_make_bank_tx("BX1", "2026-03-02", "高频供应商", "99999.99", ref_voucher_id="", row_number=2)]

    t0 = time.perf_counter()
    res = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        enable_consolidated_matching=True,
        max_bundle_size=5,
    )
    assert (time.perf_counter() - t0) < 1.0
    assert res["summary"]["is_balanced"] is True


def test_sqlite_n_to_1_persistence_and_left_join_no_double_count(tmp_path: Path) -> None:
    """N 对 1 核销结果落 SQLite 再经 LEFT JOIN 还原，银行总额绝不重复累加且 is_balanced 为 True。"""
    db_path = tmp_path / "n21_recon.db"
    init_db(db_path)

    clean_exps = [
        _make_expense("VN1", "2026-02-10", "京东企业购", "400.00", row_number=2),
        _make_expense("VN2", "2026-02-10", "京东企业购", "600.00", row_number=3),
        _make_expense("VN3", "2026-02-11", "晨光文具", "200.00", row_number=4),
    ]
    batch_id = save_audit_run(db_path, "n21.csv", clean_exps, [], [])
    db_exps = get_batch_expenses(db_path, batch_id)

    bank_txs = [
        _make_bank_tx("BN1", "2026-02-11", "京东企业购", "1000.00", ref_voucher_id="", row_number=2),
        _make_bank_tx("BN2", "2026-02-12", "晨光文具", "202.00", ref_voucher_id="VN3", row_number=3),
    ]
    recon = reconcile_ledger_and_bank(
        db_exps,
        bank_txs,
        date_tolerance_days=3,
        fee_tolerance_cents=500,
        enable_consolidated_matching=True,
    )
    save_bank_reconciliation(db_path, batch_id, bank_txs, recon["items"])

    loaded = get_bank_reconciliation(db_path, batch_id)
    assert loaded is not None
    assert loaded["summary"]["book_total"] == Decimal("1200.00")
    assert loaded["summary"]["bank_total"] == Decimal("1202.00")
    assert loaded["summary"]["matched_count"] == 3
    assert loaded["summary"]["consolidated_group_count"] == 1
    assert loaded["summary"]["fee_adjusted_count"] == 1
    assert loaded["summary"]["is_balanced"] is True


def test_fastapi_reconcile_n_to_1_params_and_validation_400(tmp_path: Path) -> None:
    """FastAPI 对账接口 N 对 1 与手续费参数生效，非法值返回 400。"""
    db_path = tmp_path / "api_n21.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_csv = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "VA1,2026-01-10,行政部,办公用品,得力办公,300.00,文具1",
                "VA2,2026-01-10,行政部,办公用品,得力办公,450.00,文具2",
            ]
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("e.csv", exp_csv, "text/csv")})
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        bank_csv = "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "BA1,2026-01-11,得力办公,750.00,,合并付款",
            ]
        ).encode("utf-8-sig")

        assert (
            client.post(
                f"/api/v1/batches/{batch_id}/reconcile",
                params={"fee_tolerance_yuan": "100"},
                files={"file": ("b.csv", bank_csv, "text/csv")},
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/v1/batches/{batch_id}/reconcile",
                params={"max_bundle_size": 1},
                files={"file": ("b.csv", bank_csv, "text/csv")},
            ).status_code
            == 400
        )

        ok = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            params={
                "enable_consolidated_matching": "true",
                "fee_tolerance_yuan": "5.00",
                "max_bundle_size": 5,
            },
            files={"file": ("b.csv", bank_csv, "text/csv")},
        )
        assert ok.status_code == 200
        s = ok.json()["summary"]
        assert s["matched_count"] == 2
        assert s["consolidated_group_count"] == 1
        assert s["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()


def test_benchmark_reconciliation_precision_leap() -> None:
    """评测提分回归断言（seed=42）：银企对账查准率与 F1 大幅跃升，合并付款与手续费假差异清零。"""
    v20 = evaluate_v20_baseline(seed=42)
    v33 = evaluate_v33_full(seed=42)

    assert v33["reconciliation_metrics"]["precision"] > v20["reconciliation_metrics"]["precision"] + 0.50
    assert v33["reconciliation_metrics"]["f1"] > v20["reconciliation_metrics"]["f1"] + 0.40
    assert v33["blind_spot_diagnosis"]["consolidated_payment_false_diffs"]["false_diff_items_fp"] == 0
    assert v33["blind_spot_diagnosis"]["bank_fee_false_mismatches"]["false_mismatch_items_fp"] == 0


def test_vat_tax_inclusive_reconciliation_logic_and_backward_compat() -> None:
    """验证不含税账面 vs 含税银行实付（13%/6%/9%）匹配、非标准税率拦截及默认向后兼容。"""
    expenses = [
        _make_expense("V-VAT-13", "2026-03-10", "神州数码有限公司", "10000.00", row_number=2, expense_id=1),
        _make_expense("V-VAT-06", "2026-03-11", "阿里云计算", "943.40", row_number=3, expense_id=2),
        _make_expense("V-VAT-09", "2026-03-12", "顺丰速运", "2000.00", row_number=4, expense_id=3),
        _make_expense("V-BAD", "2026-03-13", "异常商户", "1000.00", row_number=5, expense_id=4),
    ]
    bank_txs = [
        _make_bank_tx("BK-1", "2026-03-10", "神州数码有限公司", "11300.00", ref_voucher_id="V-VAT-13", row_number=2, tx_id=101),
        _make_bank_tx("BK-2", "2026-03-11", "阿里云计算", "1000.00", ref_voucher_id="V-VAT-06", row_number=3, tx_id=102),
        _make_bank_tx("BK-3", "2026-03-14", "顺丰速运", "2180.00", ref_voucher_id="", row_number=4, tx_id=103),
        _make_bank_tx("BK-4", "2026-03-13", "异常商户", "1075.00", ref_voucher_id="V-BAD", row_number=5, tx_id=104),
    ]

    res_off = reconcile_ledger_and_bank(expenses, bank_txs)
    assert res_off["summary"]["is_balanced"] is True
    assert res_off["summary"]["tax_adjusted_count"] == 0
    assert res_off["summary"]["matched_count"] == 0
    assert res_off["summary"]["mismatch_count"] == 3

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

    by_vid = {it["voucher_id"]: it for it in res_on["items"]}
    assert "增值税 13%" in by_vid["V-VAT-13"]["match_note"]
    assert "增值税 6%" in by_vid["V-VAT-06"]["match_note"]
    assert "增值税 9%" in by_vid["V-VAT-09"]["match_note"]
    assert by_vid["V-BAD"]["match_status"] == "AMOUNT_MISMATCH"


def test_vat_reconciliation_api_persistence(tmp_path: Path) -> None:
    """API 层开启 enable_tax_rate_matching 落库后再读取，tax_adjusted_count 与试算平衡完全一致。"""
    db_path = tmp_path / "vat_api.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-T1,2026-03-10,研发部,设备采购,戴尔中国,10000.00,不含税服务器采购\n"
            "V-T2,2026-03-12,研发部,云服务费,腾讯云,1000.00,不含税云服务\n"
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("exp.csv", exp_csv, "text/csv")})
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

        fetched = client.get(f"/api/v1/batches/{batch_id}/reconciliation")
        assert fetched.status_code == 200
        f_body = fetched.json()
        assert f_body["summary"]["tax_adjusted_count"] == 2
        assert f_body["summary"]["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()


def test_reconciler_round1_whole_voucher_multiline_match() -> None:
    """一证多行分录在银行侧按整张凭证合计一次付款时，第 1 轮必须整证核销且双边平衡。"""
    expenses = [
        _make_expense("记-202603-001", "2026-03-10", "阿里云计算", "1000.00", row_number=2, expense_id=1),
        _make_expense("记-202603-001", "2026-03-10", "阿里云计算", "2000.00", row_number=3, expense_id=2),
    ]
    bank_txs = [
        _make_bank_tx(
            "BK-WHOLE-1", "2026-03-10", "阿里云计算", "3000.00", ref_voucher_id="记-202603-001", row_number=2, tx_id=10
        )
    ]
    res = reconcile_ledger_and_bank(expenses, bank_txs)
    assert res["summary"]["is_balanced"] is True
    assert res["summary"]["matched_count"] == 2
    assert res["summary"]["mismatch_count"] == 0
    assert res["summary"]["book_only_count"] == 0
    assert res["summary"]["bank_only_count"] == 0
    assert sum(it["bank_amount_cents"] for it in res["items"]) == 300000
    assert all("整证核销" in it["match_note"] for it in res["items"])


def test_vat_3pct_takes_priority_over_fee_tolerance() -> None:
    """¥100.00 vs ¥103.00 且同时开启 5 元手续费容差与税率匹配时，优先识别为 3% 增值税。"""
    expenses = [_make_expense("V-3PCT", "2026-03-10", "打印中心", "100.00", row_number=2, expense_id=1)]
    bank_txs = [_make_bank_tx("BK-3PCT", "2026-03-11", "打印中心", "103.00", ref_voucher_id="", row_number=2, tx_id=10)]
    res = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        fee_tolerance_cents=500,
        enable_tax_rate_matching=True,
    )
    assert res["summary"]["is_balanced"] is True
    assert res["summary"]["matched_count"] == 1
    assert res["summary"]["tax_adjusted_count"] == 1
    assert res["summary"]["fee_adjusted_count"] == 0
    assert "增值税 3%" in res["items"][0]["match_note"]


def test_memo_voucher_extraction_and_split_payment_reconciliation(tmp_path: Path) -> None:
    """验证网银附言凭证号提取（防误伤纯日期）与 1 对 N 分批付款核销 + 持久化 + match_rate <= 100%。"""
    assert _extract_ref_voucher_from_memo("代付运费 凭证号:记-202611-00580 扣减50") == "记-202611-00580"
    assert _extract_ref_voucher_from_memo("报销回单 V2026-0018 差旅款") == "V2026-0018"
    assert _extract_ref_voucher_from_memo("2026-03-10 常规对公付款") == ""

    clean_b, _ = _clean_bank_raw_rows(
        [
            (
                2,
                {
                    "bank_tx_id": "BK-MEMO-1",
                    "tx_date": "2026-11-17",
                    "counterparty": "德邦物流",
                    "amount": "1500.00",
                    "ref_voucher_id": "",
                    "memo": "代付运费 凭证号:记-202611-00580 扣减差额50",
                },
            )
        ]
    )
    assert clean_b[0]["ref_voucher_id"] == "记-202611-00580"

    expenses = [
        _make_expense("V-SPLIT-1", "2026-11-10", "软通动力", "12000.00", row_number=2, expense_id=1),
        _make_expense("记-202611-00580", "2026-11-16", "德邦物流", "1550.00", row_number=3, expense_id=2),
    ]
    bank_txs = [
        _make_bank_tx(
            "BK-S1", "2026-11-10", "软通动力信息技术（集团）股份有限公司", "7000.00", memo="首笔分批款", tx_id=10
        ),
        _make_bank_tx(
            "BK-S2", "2026-11-11", "软通动力信息技术（集团）股份有限公司", "5000.00", memo="尾款分批款", tx_id=11
        ),
        _make_bank_tx(
            "BK-M1",
            "2026-11-17",
            "德邦物流股份有限公司",
            "1500.00",
            memo="代付运费 凭证号:记-202611-00580 扣减50",
            tx_id=12,
        ),
    ]

    res_off = reconcile_ledger_and_bank(
        expenses, bank_txs, enable_fuzzy_counterparty=True, enable_split_payment_matching=False
    )
    assert res_off["summary"]["is_balanced"] is True
    assert res_off["summary"]["split_payment_group_count"] == 0
    assert res_off["summary"]["mismatch_count"] == 1
    assert res_off["summary"]["book_only_count"] == 1

    res_on = reconcile_ledger_and_bank(
        expenses, bank_txs, enable_fuzzy_counterparty=True, enable_split_payment_matching=True
    )
    assert res_on["summary"]["is_balanced"] is True
    assert res_on["summary"]["split_payment_group_count"] == 1
    assert res_on["summary"]["mismatch_count"] == 1
    assert res_on["summary"]["book_only_count"] == 0
    assert res_on["summary"]["bank_only_count"] == 0
    assert res_on["summary"]["match_rate"] == 50.0

    db_path = tmp_path / "split_pay_api.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-SP1,2026-11-10,研发部,研发外包,软通动力,12000.00,阶段结算\n"
        ).encode("utf-8-sig")
        up = client.post("/api/v1/audit/upload", files={"file": ("e.csv", exp_csv, "text/csv")})
        assert up.status_code == 200
        bid = up.json()["batch_id"]

        bk_csv = (
            "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo\n"
            "B1,2026-11-10,软通动力信息技术（集团）股份有限公司,7000.00,,分批1\n"
            "B2,2026-11-11,软通动力信息技术（集团）股份有限公司,5000.00,,分批2\n"
        ).encode("utf-8-sig")
        rec = client.post(
            f"/api/v1/batches/{bid}/reconcile"
            "?enable_fuzzy_counterparty=true&enable_split_payment_matching=true",
            files={"file": ("b.csv", bk_csv, "text/csv")},
        )
        assert rec.status_code == 200
        s = rec.json()["summary"]
        assert s["is_balanced"] is True
        assert s["split_payment_group_count"] == 1
        assert s["match_rate"] == 100.0

        fetched = client.get(f"/api/v1/batches/{bid}/reconciliation").json()["summary"]
        assert fetched["split_payment_group_count"] == 1
        assert fetched["match_rate"] == 100.0
        assert fetched["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()
