"""v3.3 银企对账 N 对 1 合并付款核销 + 小额手续费容差自动化测试（pytest）。"""

from __future__ import annotations

import time
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v20_baseline, evaluate_v33_full
from src.api import app, get_db_path
from src.reconciler import reconcile_ledger_and_bank
from src.storage import (
    get_bank_reconciliation,
    get_batch_expenses,
    init_db,
    save_audit_run,
    save_bank_reconciliation,
)


def _exp(vid: str, dt: str, vendor: str, amt: str, row_num: int = 2) -> dict:
    dec = Decimal(amt)
    return {
        "row_number": row_num,
        "voucher_id": vid,
        "expense_date": dt,
        "department": "运营部",
        "category": "办公用品",
        "vendor": vendor,
        "amount": dec,
        "amount_cents": int(dec * 100),
        "note": "测试报销",
    }


def _bank(bid: str, dt: str, party: str, amt: str, ref: str = "", row_num: int = 2) -> dict:
    dec = Decimal(amt)
    return {
        "row_number": row_num,
        "bank_tx_id": bid,
        "tx_date": dt,
        "counterparty": party,
        "amount": dec,
        "amount_cents": int(dec * 100),
        "ref_voucher_id": ref,
        "memo": "测试银行转账",
    }


def test_n_to_1_consolidated_payment_and_backward_compat() -> None:
    """场景 1：3 笔报销（1200 + 850 + 450）匹配 1 笔 2500 元银行付款；关闭时保持 v2.2 旧行为。"""
    expenses = [
        _exp("V1", "2026-01-10", "得力办公", "1200.00", row_num=2),
        _exp("V2", "2026-01-10", "得力办公", "850.00", row_num=3),
        _exp("V3", "2026-01-11", "得力办公", "450.00", row_num=4),
    ]
    bank_txs = [_bank("B1", "2026-01-12", "得力办公", "2500.00", ref="", row_num=2)]

    # 默认旧模式：不合并，产生 3 条 BOOK_ONLY + 1 条 BANK_ONLY
    old_res = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3)
    assert old_res["summary"]["matched_count"] == 0
    assert old_res["summary"]["book_only_count"] == 3
    assert old_res["summary"]["bank_only_count"] == 1
    assert old_res["summary"]["is_balanced"] is True

    # v3.3 开启 N 对 1 合并付款核销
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
    """场景 2：防重复消费防线——1 笔 2500 元银行付款绝不能被两组不同报销重复核销。"""
    expenses = [
        # 组 A 合计 2500
        _exp("A1", "2026-02-01", "顺丰速运", "1500.00", row_num=2),
        _exp("A2", "2026-02-01", "顺丰速运", "1000.00", row_num=3),
        # 组 B 合计 2500
        _exp("B1", "2026-02-02", "顺丰速运", "1300.00", row_num=4),
        _exp("B2", "2026-02-02", "顺丰速运", "1200.00", row_num=5),
    ]
    bank_txs = [_bank("BNK1", "2026-02-02", "顺丰速运", "2500.00", ref="", row_num=2)]

    res = reconcile_ledger_and_bank(
        expenses, bank_txs, date_tolerance_days=3, enable_consolidated_matching=True
    )
    assert res["summary"]["matched_count"] == 2
    assert res["summary"]["book_only_count"] == 2
    assert res["summary"]["bank_only_count"] == 0
    assert res["summary"]["consolidated_group_count"] == 1
    assert res["summary"]["is_balanced"] is True


def test_bank_fee_tolerance_accepts_2_yuan_and_rejects_80_yuan() -> None:
    """场景 3：2.00 元手续费尾差在 500 分容差下核销为 MATCHED，80.00 元真实差错仍拦截为 AMOUNT_MISMATCH。"""
    expenses = [
        _exp("VF1", "2026-01-15", "齐心办公", "300.00", row_num=2),
        _exp("VF2", "2026-01-16", "齐心办公", "500.00", row_num=3),
    ]
    bank_txs = [
        _bank("BF1", "2026-01-16", "齐心办公", "302.00", ref="VF1", row_num=2),
        _bank("BF2", "2026-01-17", "齐心办公", "580.00", ref="VF2", row_num=3),
    ]

    res = reconcile_ledger_and_bank(expenses, bank_txs, date_tolerance_days=3, fee_tolerance_cents=500)
    by_vid = {it["voucher_id"]: it for it in res["items"]}

    assert by_vid["VF1"]["match_status"] == "MATCHED"
    assert "手续费尾差" in by_vid["VF1"]["match_note"]
    assert by_vid["VF2"]["match_status"] == "AMOUNT_MISMATCH"
    assert res["summary"]["fee_adjusted_count"] == 1
    assert res["summary"]["is_balanced"] is True


def test_subset_sum_combinatorial_explosion_protection() -> None:
    """场景 4：组合爆炸性能保护——同对手方 30 笔未匹配报销下剪枝搜索快速完成不卡死。"""
    expenses = [
        _exp(f"E{i}", "2026-03-01", "高频供应商", f"{100 + i * 13}.00", row_num=i + 2)
        for i in range(30)
    ]
    # 故意构造无法凑出的大额银行流水逼迫搜索遍历剪枝
    bank_txs = [_bank("BX1", "2026-03-02", "高频供应商", "99999.99", ref="", row_num=2)]

    t0 = time.perf_counter()
    res = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        enable_consolidated_matching=True,
        max_bundle_size=5,
    )
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0
    assert res["summary"]["is_balanced"] is True


def test_sqlite_n_to_1_persistence_and_left_join_no_double_count(tmp_path: Path) -> None:
    """场景 5：N 对 1 核销结果落 SQLite 再经 LEFT JOIN 还原，银行总额绝不重复累加且 is_balanced 为 True。"""
    db_path = tmp_path / "n21_recon.db"
    init_db(db_path)

    clean_exps = [
        _exp("VN1", "2026-02-10", "京东企业购", "400.00", row_num=2),
        _exp("VN2", "2026-02-10", "京东企业购", "600.00", row_num=3),
        _exp("VN3", "2026-02-11", "晨光文具", "200.00", row_num=4),
    ]
    batch_id = save_audit_run(db_path, "n21.csv", clean_exps, [], [])
    db_exps = get_batch_expenses(db_path, batch_id)

    bank_txs = [
        _bank("BN1", "2026-02-11", "京东企业购", "1000.00", ref="", row_num=2),
        _bank("BN2", "2026-02-12", "晨光文具", "202.00", ref="VN3", row_num=3),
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


def test_fastapi_reconcile_v33_params_and_validation_400(tmp_path: Path) -> None:
    """场景 6：FastAPI 对账接口新参数 200 生效，非法 fee_tolerance_yuan 或 max_bundle_size 返回 400。"""
    db_path = tmp_path / "api_v33.db"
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

        # 非法参数 -> 400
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

        # 正常开启合并付款 -> 200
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


def test_v33_benchmark_reconciliation_precision_leap() -> None:
    """场景 7：评测提分回归断言（seed=42）——v3.3 银企对账查准率与 F1 大幅跃升，两类假差异清零。"""
    v20 = evaluate_v20_baseline(seed=42)
    v33 = evaluate_v33_full(seed=42)

    assert v33["reconciliation_metrics"]["precision"] > v20["reconciliation_metrics"]["precision"] + 0.50
    assert v33["reconciliation_metrics"]["f1"] > v20["reconciliation_metrics"]["f1"] + 0.40
    assert v33["blind_spot_diagnosis"]["consolidated_payment_false_diffs"]["false_diff_items_fp"] == 0
    assert v33["blind_spot_diagnosis"]["bank_fee_false_mismatches"]["false_mismatch_items_fp"] == 0
