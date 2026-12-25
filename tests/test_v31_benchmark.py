"""v3.1 审计与银企对账评测基准自动化测试（pytest）。

验证目标：
1. 可复现性：相同 seed 两次评测产出的 TP/FP/FN 与全部指标分毫不差；
2. 数据规模与标注完整性：流水 >= 1,000 笔，标签无缺失，金额均为合法 Decimal；
3. 指标计算正确性：Precision/Recall/F1/FPR 均在 [0.0, 1.0] 且与混淆矩阵算术一致；
4. 尺子有效性：当前 v2.0 必须真实暴露实体变体漏报与合并付款假差异。
"""

from __future__ import annotations

from decimal import Decimal

from benchmarks.dataset_builder import build_benchmark_dataset
from benchmarks.evaluate import evaluate_v20_baseline


def test_benchmark_reproducibility_with_same_seed() -> None:
    """场景 1：相同 seed 运行两次评测，TP/FP/FN 与全部指标分毫不差。"""
    r1 = evaluate_v20_baseline(seed=42)
    r2 = evaluate_v20_baseline(seed=42)

    assert r1["dataset_stats"] == r2["dataset_stats"]
    assert r1["overall_audit_metrics"] == r2["overall_audit_metrics"]
    assert r1["rule_metrics"] == r2["rule_metrics"]
    assert r1["reconciliation_metrics"] == r2["reconciliation_metrics"]
    assert r1["blind_spot_diagnosis"] == r2["blind_spot_diagnosis"]


def test_dataset_scale_and_ground_truth_integrity() -> None:
    """场景 2：报销流水 >= 1,000 笔，Ground Truth 标注无缺失，所有金额为合法正 Decimal。"""
    ds = build_benchmark_dataset(seed=42)
    expenses = ds["expenses"]
    bank_txs = ds["bank_txs"]
    gt_exp = ds["ground_truth"]["expenses"]
    gt_bank = ds["ground_truth"]["bank_txs"]

    assert len(expenses) >= 1000
    assert len(bank_txs) > 0
    assert len(gt_exp) == len(expenses)
    assert len(gt_bank) == len(bank_txs)

    for exp in expenses:
        vid = exp["voucher_id"]
        assert vid in gt_exp
        assert gt_exp[vid]["label"]
        assert isinstance(exp["amount"], Decimal)
        assert exp["amount"] > 0

    for btx in bank_txs:
        bid = btx["bank_tx_id"]
        assert bid in gt_bank
        assert gt_bank[bid]["recon_label"]
        assert isinstance(btx["amount"], Decimal)
        assert btx["amount"] > 0


def test_metrics_bounds_and_arithmetic_consistency() -> None:
    """场景 3：Precision/Recall/F1/FPR 全部落在 [0.0, 1.0] 且与 TP/FP/FN/TN 算术一致。"""
    report = evaluate_v20_baseline(seed=42)
    metric_blocks = [
        report["overall_audit_metrics"],
        report["reconciliation_metrics"],
        *report["rule_metrics"].values(),
    ]

    for m in metric_blocks:
        tp, fp, fn, tn = m["tp"], m["fp"], m["fn"], m["tn"]
        assert tp >= 0 and fp >= 0 and fn >= 0 and tn >= 0
        for key in ("precision", "recall", "f1", "fpr"):
            assert 0.0 <= m[key] <= 1.0

        exp_p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        exp_r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        exp_f1 = (2 * exp_p * exp_r / (exp_p + exp_r)) if (exp_p + exp_r) > 0 else 0.0
        exp_fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0

        assert m["precision"] == round(exp_p, 4)
        assert m["recall"] == round(exp_r, 4)
        assert m["f1"] == round(exp_f1, 4)
        assert m["fpr"] == round(exp_fpr, 4)


def test_benchmark_exposes_real_v20_blind_spots() -> None:
    """场景 4：尺子有效性验证——当前 v2.0 必须暴露出实体变体漏报与多条合并付款假差异。"""
    report = evaluate_v20_baseline(seed=42)
    bs = report["blind_spot_diagnosis"]

    # 实体变体重复与拆单必须存在漏报
    assert bs["fuzzy_vendor_duplicate"]["missed_fn"] >= 1
    assert bs["fuzzy_vendor_split"]["missed_fn"] >= 1

    # 合并付款（N 对 1）与手续费尾差必须暴露出假差异
    assert bs["consolidated_payment_false_diffs"]["false_diff_items_fp"] >= 10
    assert bs["bank_fee_false_mismatches"]["false_mismatch_items_fp"] >= 1
