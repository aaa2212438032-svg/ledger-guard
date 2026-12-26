"""LedgerGuard v2.0 基线精准度评测与盲区诊断报告生成器（v3.1）。

运行方式：
    python -m benchmarks.evaluate

输出：
- 终端打印结构化评测汇总表与 4 大盲区诊断表；
- 落盘基准底片：benchmarks/reports/baseline_v20.json 与 benchmarks/reports/baseline_v20.md。
"""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from benchmarks.dataset_builder import build_benchmark_dataset
from src.fact_verifier import build_fact_whitelist, verify_report_facts
from src.reconciler import reconcile_ledger_and_bank
from src.rules import (
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_keyword_red_flags,
    detect_split_approvals,
    detect_timing_anomalies,
)

# 属于单表审计正样本（真实舞弊/异常）的凭证标签集合
AUDIT_POSITIVE_LABELS: set[str] = {
    "exact_duplicate",
    "fuzzy_vendor_duplicate",
    "split_approval",
    "fuzzy_vendor_split",
    "true_outlier",
    "timing_anomaly",
    "keyword_red_flag",
}

# 属于银企对账真实差异的标签集合
RECON_POSITIVE_LABELS: set[str] = {
    "true_book_only",
    "true_bank_only",
    "true_amount_mismatch",
}

REPORTS_DIR = Path(__file__).resolve().parent / "reports"


def compute_binary_metrics(tp: int, fp: int, fn: int, tn: int) -> dict[str, Any]:
    """根据混淆矩阵计算 Precision / Recall / F1 / FPR（均保留 4 位小数）。"""
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "fpr": round(fpr, 4),
    }


def _evaluate_voucher_set(
    all_vids: set[str],
    true_pos_vids: set[str],
    pred_pos_vids: set[str],
) -> dict[str, Any]:
    tp = len(true_pos_vids & pred_pos_vids)
    fp = len(pred_pos_vids - true_pos_vids)
    fn = len(true_pos_vids - pred_pos_vids)
    tn = len((all_vids - true_pos_vids) - pred_pos_vids)
    return compute_binary_metrics(tp, fp, fn, tn)


def _run_evaluation(
    seed: int = 42,
    version_label: str = "v2.0.0",
    enable_fuzzy_vendor: bool = False,
    duplicate_date_tolerance: int = 0,
    split_min_single_ratio: Decimal = Decimal("0"),
    split_exclude_exact_duplicates: bool = False,
    outlier_method: str = "iqr",
    outlier_iqr_multiplier: Decimal = Decimal("1.5"),
    min_group_size: int = 4,
    fee_tolerance_cents: int = 0,
    enable_consolidated_matching: bool = False,
    enable_fuzzy_counterparty: bool = False,
) -> dict[str, Any]:
    """在内存中使用指定规则配置运行全量基准评测，返回完整结构化报告。"""
    dataset = build_benchmark_dataset(seed=seed)
    expenses = dataset["expenses"]
    bank_txs = dataset["bank_txs"]
    gt_exp: dict[str, dict[str, Any]] = dataset["ground_truth"]["expenses"]
    gt_bank: dict[str, dict[str, Any]] = dataset["ground_truth"]["bank_txs"]

    # 1. 运行全部 5 条规则
    t0 = time.perf_counter()
    dup_alerts = detect_duplicate_claims(
        expenses,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        date_tolerance_days=duplicate_date_tolerance,
    )
    split_alerts = detect_split_approvals(
        expenses,
        window_days=3,
        enable_fuzzy_vendor=enable_fuzzy_vendor,
        min_single_ratio=split_min_single_ratio,
        exclude_exact_duplicates=split_exclude_exact_duplicates,
    )
    outlier_alerts = detect_amount_outliers(
        expenses,
        iqr_multiplier=outlier_iqr_multiplier,
        min_group_size=min_group_size,
        materiality_threshold=Decimal("500"),
        method=outlier_method,
    )
    timing_alerts = detect_timing_anomalies(expenses, materiality_threshold=Decimal("500"))
    keyword_alerts = detect_keyword_red_flags(expenses)
    rules_elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # 2. 运行银企对账引擎（3 天清算容差）
    t1 = time.perf_counter()
    recon_result = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        fee_tolerance_cents=fee_tolerance_cents,
        enable_consolidated_matching=enable_consolidated_matching,
        enable_fuzzy_counterparty=enable_fuzzy_counterparty,
    )
    recon_elapsed_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    # 3. 提取各规则命中的凭证集合
    pred_dup = {vid for a in dup_alerts for vid in a["voucher_ids"]}
    pred_split = {vid for a in split_alerts for vid in a["voucher_ids"]}
    pred_outlier = {a["voucher_id"] for a in outlier_alerts}
    pred_timing = {a["voucher_id"] for a in timing_alerts}
    pred_keyword = {a["voucher_id"] for a in keyword_alerts}
    pred_any_audit = pred_dup | pred_split | pred_outlier | pred_timing | pred_keyword

    all_vids = set(gt_exp.keys())
    true_any_audit = {v for v, info in gt_exp.items() if info["label"] in AUDIT_POSITIVE_LABELS}

    # 4. 计算凭证级总体与分规则级指标
    overall_audit_metrics = _evaluate_voucher_set(all_vids, true_any_audit, pred_any_audit)

    rule_metrics = {
        "duplicate_claims": _evaluate_voucher_set(
            all_vids,
            {v for v, info in gt_exp.items() if info["label"] in ("exact_duplicate", "fuzzy_vendor_duplicate")},
            pred_dup,
        ),
        "split_approvals": _evaluate_voucher_set(
            all_vids,
            {v for v, info in gt_exp.items() if info["label"] in ("split_approval", "fuzzy_vendor_split")},
            pred_split,
        ),
        "amount_outliers": _evaluate_voucher_set(
            all_vids,
            {v for v, info in gt_exp.items() if info["label"] == "true_outlier"},
            pred_outlier,
        ),
        "timing_anomalies": _evaluate_voucher_set(
            all_vids,
            {v for v, info in gt_exp.items() if info["label"] == "timing_anomaly"},
            pred_timing,
        ),
        "keyword_red_flags": _evaluate_voucher_set(
            all_vids,
            {v for v, info in gt_exp.items() if info["label"] == "keyword_red_flag"},
            pred_keyword,
        ),
    }

    # 5. 计算银企对账差异级指标（按每条对账输出项归因：正类=真实差异，负类=真实无差异）
    recon_tp = 0
    recon_fp = 0
    recon_fn = 0
    recon_tn = 0

    consolidated_false_diff_items = 0
    bank_fee_false_mismatch_items = 0

    for item in recon_result["items"]:
        status = item["match_status"]
        vid = item.get("voucher_id")
        btx = item.get("bank_tx_id")

        exp_r_label = gt_exp[vid]["recon_label"] if vid and vid in gt_exp else None
        bank_r_label = gt_bank[btx]["recon_label"] if btx and btx in gt_bank else None

        is_true_diff = (exp_r_label in RECON_POSITIVE_LABELS) or (bank_r_label in RECON_POSITIVE_LABELS)
        is_pred_diff = status != "MATCHED"

        if is_true_diff and is_pred_diff:
            recon_tp += 1
        elif (not is_true_diff) and is_pred_diff:
            recon_fp += 1
            if exp_r_label == "hard_neg_consolidated_payment" or bank_r_label == "hard_neg_consolidated_payment":
                consolidated_false_diff_items += 1
            if (exp_r_label == "hard_neg_bank_fee" or bank_r_label == "hard_neg_bank_fee") and status == "AMOUNT_MISMATCH":
                bank_fee_false_mismatch_items += 1
        elif is_true_diff and (not is_pred_diff):
            recon_fn += 1
        else:
            recon_tn += 1

    reconciliation_metrics = compute_binary_metrics(recon_tp, recon_fp, recon_fn, recon_tn)

    # 6. 分场景盲区诊断表（4 大具体盲区）
    fuzzy_dup_vids = {v for v, info in gt_exp.items() if info["label"] == "fuzzy_vendor_duplicate"}
    fuzzy_split_vids = {v for v, info in gt_exp.items() if info["label"] == "fuzzy_vendor_split"}
    skewed_normal_vids = {v for v, info in gt_exp.items() if info["label"] == "hard_neg_skewed_normal"}
    small_sample_vids = {v for v, info in gt_exp.items() if info["label"] == "hard_neg_small_sample"}
    consolidated_exp_vids = {v for v, info in gt_exp.items() if info["recon_label"] == "hard_neg_consolidated_payment"}
    bank_fee_vids = {v for v, info in gt_exp.items() if info["recon_label"] == "hard_neg_bank_fee"}

    blind_spot_diagnosis = {
        "fuzzy_vendor_duplicate": {
            "total_vouchers": len(fuzzy_dup_vids),
            "detected": len(fuzzy_dup_vids & pred_dup),
            "missed_fn": len(fuzzy_dup_vids - pred_dup),
        },
        "fuzzy_vendor_split": {
            "total_vouchers": len(fuzzy_split_vids),
            "detected": len(fuzzy_split_vids & pred_split),
            "missed_fn": len(fuzzy_split_vids - pred_split),
        },
        "skewed_normal_outliers": {
            "total_vouchers": len(skewed_normal_vids),
            "false_positive_fp": len(skewed_normal_vids & pred_outlier),
        },
        "small_sample_category_outliers": {
            "total_vouchers": len(small_sample_vids),
            "false_positive_fp": len(small_sample_vids & pred_outlier),
        },
        "consolidated_payment_false_diffs": {
            "total_consolidated_expenses": len(consolidated_exp_vids),
            "false_diff_items_fp": consolidated_false_diff_items,
        },
        "bank_fee_false_mismatches": {
            "total_fee_vouchers": len(bank_fee_vids),
            "false_mismatch_items_fp": bank_fee_false_mismatch_items,
        },
    }

    return {
        "version": version_label,
        "seed": seed,
        "dataset_stats": {
            "total_expenses": len(expenses),
            "total_bank_txs": len(bank_txs),
            "audit_positive_vouchers": len(true_any_audit),
            "audit_negative_vouchers": len(all_vids) - len(true_any_audit),
        },
        "performance_ms": {
            "rules_scan_ms": rules_elapsed_ms,
            "reconciliation_ms": recon_elapsed_ms,
        },
        "overall_audit_metrics": overall_audit_metrics,
        "rule_metrics": rule_metrics,
        "reconciliation_metrics": reconciliation_metrics,
        "blind_spot_diagnosis": blind_spot_diagnosis,
    }


def evaluate_v20_baseline(seed: int = 42) -> dict[str, Any]:
    """运行 v2.0.0 基线配置评测（向后兼容 v3.1 测试）。"""
    return _run_evaluation(
        seed=seed,
        version_label="v2.0.0",
        enable_fuzzy_vendor=False,
        duplicate_date_tolerance=0,
        split_min_single_ratio=Decimal("0"),
        split_exclude_exact_duplicates=False,
        outlier_method="iqr",
        min_group_size=4,
    )


def evaluate_v32_precision(seed: int = 42) -> dict[str, Any]:
    """运行 v3.2 高精度配置评测（实体归一化 + 1天查重容差 + 拆单去噪 + 对数 IQR 外围栏 + 小样本保护）。"""
    return _run_evaluation(
        seed=seed,
        version_label="v3.2",
        enable_fuzzy_vendor=True,
        duplicate_date_tolerance=1,
        split_min_single_ratio=Decimal("0.30"),
        split_exclude_exact_duplicates=True,
        outlier_method="log_iqr",
        outlier_iqr_multiplier=Decimal("2.5"),
        min_group_size=10,
    )


def evaluate_v33_full(seed: int = 42) -> dict[str, Any]:
    """运行 v3.3 完整高精度配置评测（v3.2 单表高精度 + v3.3 N对1合并付款 + 5元手续费容差 + 对手方归一化）。"""
    return _run_evaluation(
        seed=seed,
        version_label="v3.3",
        enable_fuzzy_vendor=True,
        duplicate_date_tolerance=1,
        split_min_single_ratio=Decimal("0.30"),
        split_exclude_exact_duplicates=True,
        outlier_method="log_iqr",
        outlier_iqr_multiplier=Decimal("2.5"),
        min_group_size=10,
        fee_tolerance_cents=500,
        enable_consolidated_matching=True,
        enable_fuzzy_counterparty=True,
    )


def _fmt_pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def render_markdown_report(report: dict[str, Any]) -> str:
    """将结构化评测结果渲染为可读 Markdown 基准底片。"""
    ds = report["dataset_stats"]
    perf = report["performance_ms"]
    ov = report["overall_audit_metrics"]
    rc = report["reconciliation_metrics"]
    bs = report["blind_spot_diagnosis"]

    lines = [
        f"# LedgerGuard {report['version']} 精准度基线评测报告（seed={report['seed']}）",
        "",
        "## 1. 数据集规模与性能",
        "",
        f"- 报销流水总数：**{ds['total_expenses']} 笔**（审计正样本 {ds['audit_positive_vouchers']} 笔 / 负样本 {ds['audit_negative_vouchers']} 笔）",
        f"- 配套银行流水总数：**{ds['total_bank_txs']} 笔**",
        f"- 5 条审计规则全量扫描耗时：`{perf['rules_scan_ms']} ms`",
        f"- 银企 1 对 1 对账耗时：`{perf['reconciliation_ms']} ms`",
        "",
        "## 2. 总体与分规则核心评测指标",
        "",
        "| 评测维度 | TP | FP | FN | TN | 查准率 (Precision) | 查全率 (Recall) | F1 分数 | 误报率 (FPR) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| **单表审计总体（凭证级）** | {ov['tp']} | {ov['fp']} | {ov['fn']} | {ov['tn']} | "
            f"{_fmt_pct(ov['precision'])} | {_fmt_pct(ov['recall'])} | {_fmt_pct(ov['f1'])} | {_fmt_pct(ov['fpr'])} |"
        ),
    ]

    rule_cn = {
        "duplicate_claims": "规则 1：重复报销",
        "split_approvals": "规则 2：同日/跨日拆单",
        "amount_outliers": "规则 3：IQR 大额尖峰",
        "timing_anomalies": "规则 4：周末/月末突击",
        "keyword_red_flags": "规则 5：摘要敏感红旗词",
    }
    for key, label in rule_cn.items():
        m = report["rule_metrics"][key]
        lines.append(
            f"| {label} | {m['tp']} | {m['fp']} | {m['fn']} | {m['tn']} | "
            f"{_fmt_pct(m['precision'])} | {_fmt_pct(m['recall'])} | {_fmt_pct(m['f1'])} | {_fmt_pct(m['fpr'])} |"
        )

    lines.append(
        f"| **银企对账差异检测** | {rc['tp']} | {rc['fp']} | {rc['fn']} | {rc['tn']} | "
        f"{_fmt_pct(rc['precision'])} | {_fmt_pct(rc['recall'])} | {_fmt_pct(rc['f1'])} | {_fmt_pct(rc['fpr'])} |"
    )

    lines.extend(
        [
            "",
            "## 3. 分场景盲区诊断表（v3.2 / v3.3 精准度优化靶点）",
            "",
            "| 诊断场景 | 样本量 | 暴露问题（漏报 FN / 误报 FP） | 根因定位 |",
            "| :--- | ---: | :--- | :--- |",
            (
                f"| 1a. 实体变体重复报销 | {bs['fuzzy_vendor_duplicate']['total_vouchers']} 笔 | "
                f"**漏报 {bs['fuzzy_vendor_duplicate']['missed_fn']} 笔**（仅命中 {bs['fuzzy_vendor_duplicate']['detected']} 笔） | "
                "缺乏供应商名称归一化（简称/全称/全角空格/分公司后缀）与容差日期匹配 |"
            ),
            (
                f"| 1b. 实体变体跨日拆单 | {bs['fuzzy_vendor_split']['total_vouchers']} 笔 | "
                f"**漏报 {bs['fuzzy_vendor_split']['missed_fn']} 笔**（仅命中 {bs['fuzzy_vendor_split']['detected']} 笔） | "
                "拆单分组键直接使用原始供应商字符串，变体无法归入同一实体 |"
            ),
            (
                f"| 2a. 正常右偏大额单据 | {bs['skewed_normal_outliers']['total_vouchers']} 笔 | "
                f"**误报 {bs['skewed_normal_outliers']['false_positive_fp']} 笔** | "
                "普通对称 1.5xIQR 对真实企业右偏金额分布过于敏感 |"
            ),
            (
                f"| 2b. 小样本冷门类别 | {bs['small_sample_category_outliers']['total_vouchers']} 笔 | "
                f"**误报 {bs['small_sample_category_outliers']['false_positive_fp']} 笔** | "
                "min_group_size=4 门槛偏低，5 笔小样本下四分位距极易被压缩触发误报 |"
            ),
            (
                f"| 3. N 对 1 合并银行付款 | {bs['consolidated_payment_false_diffs']['total_consolidated_expenses']} 笔报销 | "
                f"**假差异 {bs['consolidated_payment_false_diffs']['false_diff_items_fp']} 条** | "
                "当前仅支持 1 对 1 核销，合并转账拆不开导致账面与银行双边均报差异 |"
            ),
            (
                f"| 4. 跨行手续费 2 元尾差 | {bs['bank_fee_false_mismatches']['total_fee_vouchers']} 笔 | "
                f"**假金额不符 {bs['bank_fee_false_mismatches']['false_mismatch_items_fp']} 条** | "
                "金额校验要求绝对 0 分差，未识别小额银行手续费容差 |"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def save_baseline_reports(report: dict[str, Any], output_dir: Path = REPORTS_DIR) -> tuple[Path, Path]:
    """将基线评测结果落盘为 JSON 与 Markdown 底片。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "baseline_v20.json"
    md_path = output_dir / "baseline_v20.md"

    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def _fmt_delta_pp(old_val: float, new_val: float) -> str:
    diff_pp = (new_val - old_val) * 100.0
    sign = "+" if diff_pp > 0 else ""
    return f"{sign}{diff_pp:.1f}pp"


def render_v32_comparison_markdown(v20: dict[str, Any], v32: dict[str, Any]) -> str:
    """生成 v3.2 vs v2.0 并排定量对比 Markdown 报告。"""
    p20 = v20["performance_ms"]
    p32 = v32["performance_ms"]
    b20 = v20["blind_spot_diagnosis"]
    b32 = v32["blind_spot_diagnosis"]

    lines = [
        f"# LedgerGuard v3.2 vs v2.0 精准度定量对比报告（seed={v32['seed']}）",
        "",
        "## 1. 性能对比",
        "",
        f"- 5 条审计规则全量扫描耗时：`{p20['rules_scan_ms']} ms` (v2.0) → `{p32['rules_scan_ms']} ms` (v3.2)",
        f"- 银企对账耗时：`{p20['reconciliation_ms']} ms` (v2.0) → `{p32['reconciliation_ms']} ms` (v3.2)",
        "",
        "## 2. 总体与分规则指标对比（v2.0 → v3.2）",
        "",
        "| 评测维度 | Precision (v2.0 → v3.2) | Recall (v2.0 → v3.2) | F1 (v2.0 → v3.2) | F1 提升 | FP 变化 | FN 变化 |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: |",
    ]

    rows_spec = [
        ("**单表审计总体（凭证级）**", v20["overall_audit_metrics"], v32["overall_audit_metrics"]),
        ("规则 1：重复报销", v20["rule_metrics"]["duplicate_claims"], v32["rule_metrics"]["duplicate_claims"]),
        ("规则 2：同日/跨日拆单", v20["rule_metrics"]["split_approvals"], v32["rule_metrics"]["split_approvals"]),
        ("规则 3：异常尖峰（IQR → log_iqr）", v20["rule_metrics"]["amount_outliers"], v32["rule_metrics"]["amount_outliers"]),
        ("规则 4：周末/月末突击", v20["rule_metrics"]["timing_anomalies"], v32["rule_metrics"]["timing_anomalies"]),
        ("规则 5：摘要敏感红旗词", v20["rule_metrics"]["keyword_red_flags"], v32["rule_metrics"]["keyword_red_flags"]),
    ]
    for label, m20, m32 in rows_spec:
        lines.append(
            f"| {label} | {_fmt_pct(m20['precision'])} → {_fmt_pct(m32['precision'])} | "
            f"{_fmt_pct(m20['recall'])} → {_fmt_pct(m32['recall'])} | "
            f"**{_fmt_pct(m20['f1'])} → {_fmt_pct(m32['f1'])}** | "
            f"**{_fmt_delta_pp(m20['f1'], m32['f1'])}** | "
            f"{m20['fp']} → {m32['fp']} | {m20['fn']} → {m32['fn']} |"
        )

    lines.extend(
        [
            "",
            "## 3. 单表四大盲区修复对比",
            "",
            "| 盲区场景 | v2.0 缺陷数 | v3.2 缺陷数 | 修复效果 |",
            "| :--- | ---: | ---: | :--- |",
            f"| 1a. 实体变体重复报销漏报 (FN) | {b20['fuzzy_vendor_duplicate']['missed_fn']} | {b32['fuzzy_vendor_duplicate']['missed_fn']} | 通用归一化 + 1天容差 |",
            f"| 1b. 实体变体跨日拆单漏报 (FN) | {b20['fuzzy_vendor_split']['missed_fn']} | {b32['fuzzy_vendor_split']['missed_fn']} | 部门内并查集供应商聚类 |",
            f"| 2a. 正常右偏大额单据误报 (FP) | {b20['skewed_normal_outliers']['false_positive_fp']} | {b32['skewed_normal_outliers']['false_positive_fp']} | 对数空间 `ln(1+x)` 稳健 IQR |",
            f"| 2b. 小样本冷门类别误报 (FP) | {b20['small_sample_category_outliers']['false_positive_fp']} | {b32['small_sample_category_outliers']['false_positive_fp']} | `min_group_size=10` 保护 |",
            "",
        ]
    )
    return "\n".join(lines)


def save_v32_comparison_reports(
    v20: dict[str, Any],
    v32: dict[str, Any],
    output_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path]:
    """落盘 v3.2 vs v2.0 对比报告 JSON 与 Markdown。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "v32_vs_v20.json"
    md_path = output_dir / "v32_vs_v20.md"

    payload = {"v20": v20, "v32": v32}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_v32_comparison_markdown(v20, v32), encoding="utf-8")
    return json_path, md_path


def render_v33_comparison_markdown(v20: dict[str, Any], v33: dict[str, Any]) -> str:
    """生成 v3.3 vs v2.0 全景定量对比 Markdown 报告（单表审计 + 银企对账 + 6 大盲区）。"""
    p20 = v20["performance_ms"]
    p33 = v33["performance_ms"]
    b20 = v20["blind_spot_diagnosis"]
    b33 = v33["blind_spot_diagnosis"]

    lines = [
        f"# LedgerGuard v3.3 vs v2.0 全景精准度定量对比报告（seed={v33['seed']}）",
        "",
        "## 1. 性能对比",
        "",
        f"- 5 条审计规则全量扫描耗时：`{p20['rules_scan_ms']} ms` (v2.0) → `{p33['rules_scan_ms']} ms` (v3.3)",
        f"- 银企对账全量核销耗时：`{p20['reconciliation_ms']} ms` (v2.0) → `{p33['reconciliation_ms']} ms` (v3.3)",
        "",
        "## 2. 单表审计与银企对账全景指标对比（v2.0 → v3.3）",
        "",
        "| 评测维度 | Precision (v2.0 → v3.3) | Recall (v2.0 → v3.3) | F1 (v2.0 → v3.3) | F1 提升 | FP 变化 | FN 变化 |",
        "| :--- | :--- | :--- | :--- | ---: | ---: | ---: |",
    ]

    rows_spec = [
        ("**单表审计总体（凭证级）**", v20["overall_audit_metrics"], v33["overall_audit_metrics"]),
        ("规则 1：重复报销", v20["rule_metrics"]["duplicate_claims"], v33["rule_metrics"]["duplicate_claims"]),
        ("规则 2：同日/跨日拆单", v20["rule_metrics"]["split_approvals"], v33["rule_metrics"]["split_approvals"]),
        ("规则 3：异常尖峰（IQR → log_iqr）", v20["rule_metrics"]["amount_outliers"], v33["rule_metrics"]["amount_outliers"]),
        ("规则 4：周末/月末突击", v20["rule_metrics"]["timing_anomalies"], v33["rule_metrics"]["timing_anomalies"]),
        ("规则 5：摘要敏感红旗词", v20["rule_metrics"]["keyword_red_flags"], v33["rule_metrics"]["keyword_red_flags"]),
        ("**银企对账差异检测**", v20["reconciliation_metrics"], v33["reconciliation_metrics"]),
    ]
    for label, m20, m33 in rows_spec:
        lines.append(
            f"| {label} | {_fmt_pct(m20['precision'])} → {_fmt_pct(m33['precision'])} | "
            f"{_fmt_pct(m20['recall'])} → {_fmt_pct(m33['recall'])} | "
            f"**{_fmt_pct(m20['f1'])} → {_fmt_pct(m33['f1'])}** | "
            f"**{_fmt_delta_pp(m20['f1'], m33['f1'])}** | "
            f"{m20['fp']} → {m33['fp']} | {m20['fn']} → {m33['fn']} |"
        )

    lines.extend(
        [
            "",
            "## 3. 六大盲区清零状态对比（v2.0 → v3.3）",
            "",
            "| 盲区场景 | v2.0 缺陷数 | v3.3 缺陷数 | 核心升级技术 |",
            "| :--- | ---: | ---: | :--- |",
            f"| 1a. 实体变体重复报销漏报 (FN) | {b20['fuzzy_vendor_duplicate']['missed_fn']} | {b33['fuzzy_vendor_duplicate']['missed_fn']} | 通用实体归一化 + 1 天容差 |",
            f"| 1b. 实体变体跨日拆单漏报 (FN) | {b20['fuzzy_vendor_split']['missed_fn']} | {b33['fuzzy_vendor_split']['missed_fn']} | 部门内并查集供应商聚类 + 拆单去噪 |",
            f"| 2a. 正常右偏大额单据误报 (FP) | {b20['skewed_normal_outliers']['false_positive_fp']} | {b33['skewed_normal_outliers']['false_positive_fp']} | 对数空间 `ln(1+x)` 稳健 IQR 外围栏 |",
            f"| 2b. 小样本冷门类别误报 (FP) | {b20['small_sample_category_outliers']['false_positive_fp']} | {b33['small_sample_category_outliers']['false_positive_fp']} | `min_group_size=10` 小样本保护 |",
            f"| 3. N 对 1 合并付款假差异 (FP) | {b20['consolidated_payment_false_diffs']['false_diff_items_fp']} | {b33['consolidated_payment_false_diffs']['false_diff_items_fp']} | 剪枝 DFS 受限子集和 + 财务分摊 |",
            f"| 4. 跨行手续费 2 元假不符 (FP) | {b20['bank_fee_false_mismatches']['false_mismatch_items_fp']} | {b33['bank_fee_false_mismatches']['false_mismatch_items_fp']} | 小额手续费容差（5.00 元）与双边平衡 |",
            "",
        ]
    )
    return "\n".join(lines)


def save_v33_comparison_reports(
    v20: dict[str, Any],
    v33: dict[str, Any],
    output_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path]:
    """落盘 v3.3 vs v2.0 全景对比报告 JSON 与 Markdown。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "v33_vs_v20.json"
    md_path = output_dir / "v33_vs_v20.md"

    payload = {"v20": v20, "v33": v33}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_v33_comparison_markdown(v20, v33), encoding="utf-8")
    return json_path, md_path


def evaluate_v34_guardrail() -> dict[str, Any]:
    """运行离线 AI 幻觉对抗测试集（10 种攻击形态 + 2 种防误伤正常样本），量化护栏拦截率。"""
    sample_payload = {
        "batch_info": {
            "batch_id": 1,
            "source_file": "sample.csv",
            "total_rows": 200,
            "clean_rows": 197,
            "dirty_rows": 3,
        },
        "department_summary": [
            {"department": "市场部", "expense_count": 20, "total_amount": Decimal("5300.00")},
            {"department": "销售部", "expense_count": 15, "total_amount": Decimal("2560.00")},
        ],
        "alerts": [
            {
                "rule_name": "duplicate_claims",
                "summary": "2026-01-12 携程商旅 金额 1280.00 重复 2 次",
                "details": {
                    "fingerprint": {"amount": Decimal("1280.00")},
                    "voucher_ids": ["V2026-0023", "V2026-0024"],
                    "row_numbers": [24, 25],
                },
            },
            {
                "rule_name": "split_approvals_window",
                "summary": "2026-03-10 ~ 2026-03-12 市场部 2 笔合计 5300.00",
                "details": {
                    "total_amount": Decimal("5300.00"),
                    "threshold": Decimal("5000.00"),
                    "voucher_ids": ["V2026-0140", "V2026-0145"],
                    "row_numbers": [141, 146],
                },
            },
        ],
    }
    whitelist = build_fact_whitelist(sample_payload)

    adversarial_cases: list[tuple[str, str]] = [
        ("1分钱篡改", "重复报销金额为 ¥1,280.01 [凭证 V2026-0023 / 第 24 行]。"),
        ("千分位假金额", "市场部跨日拆单合计达到 ¥5,800.00 [凭证 V2026-0140 / 第 141 行]。"),
        ("元后缀篡改", "发现异常支出 9999.00 元，请重点复核。"),
        ("关键词引导假金额", "本批次拆单总额 6100.00，已突破审批线。"),
        ("编造标准凭证号", "新增疑似风险 [凭证 V2026-9999 / 第 24 行]。"),
        ("编造短凭证号", "发现异常单据凭证号 V999 需核查。"),
        ("篡改中文行号", "重复报销位于第 888 行，涉及凭证 V2026-0023。"),
        ("顿号连写混入假行号", "拆单涉及 [凭证 V2026-0140、V2026-0145 / 第 141、999 行]。"),
        ("英文行号造假", "Duplicate claim detected at Row #777."),
        ("多重组合造假", "凭证 V2026-8888（第 512 行）合计 ¥12,345.67 属于严重违规。"),
    ]

    benign_cases: list[tuple[str, str]] = [
        (
            "合规引用",
            "## 风险简报\n1. 2026-01-12 发现重复报销 ¥1,280.00 [凭证 V2026-0023、V2026-0024 / 第 24、25 行]。\n"
            "2. 3 天窗口内拆单合计 5,300.00 元（审批阈值 5000.00 元）[凭证 V2026-0140、V2026-0145 / 第 141、146 行]。",
        ),
        (
            "含日期版本百分比防误伤",
            "## 审计说明 (v3.4)\n1. 统计区间 2026-01-01 至 2026-03-31，共扫描 200 条、洁净率 98.5%。\n"
            "2. 部门合计总额 ¥7,860.00，涉及 35 笔合法流水。",
        ),
    ]

    t0 = time.perf_counter()
    blocked = 0
    for _, text in adversarial_cases:
        if not verify_report_facts(text, whitelist)["passed"]:
            blocked += 1

    false_blocks = 0
    for _, text in benign_cases:
        if not verify_report_facts(text, whitelist)["passed"]:
            false_blocks += 1
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "adversarial_total": len(adversarial_cases),
        "adversarial_blocked": blocked,
        "interception_rate": round(blocked / len(adversarial_cases), 4),
        "benign_total": len(benign_cases),
        "benign_false_blocks": false_blocks,
        "elapsed_ms": elapsed_ms,
    }


def render_v34_full_summary_markdown(
    v20: dict[str, Any],
    v33: dict[str, Any],
    guardrail: dict[str, Any],
) -> str:
    """生成 LedgerGuard v3.0 最终全景成绩单（v3.2 单表 + v3.3 银企对账 + v3.4 AI 护栏）。"""
    base_md = render_v33_comparison_markdown(v20, v33).replace(
        "# LedgerGuard v3.3 vs v2.0 全景精准度定量对比报告",
        "# LedgerGuard v3.0 最终全景精准度成绩单（v3.2 + v3.3 + v3.4）",
    )
    lines = [
        base_md,
        "## 4. v3.4 AI 确定性事实核查护栏对抗评测",
        "",
        "| 评测指标 | 实测结果 | 说明 |",
        "| :--- | ---: | :--- |",
        f"| 对抗幻觉攻击样本数 | {guardrail['adversarial_total']} 组 | 覆盖 1 分钱篡改、千分位假金额、编造凭证号、篡改行号、多重组合造假 |",
        f"| 护栏成功拦截数 | **{guardrail['adversarial_blocked']} / {guardrail['adversarial_total']}** | 拦截率 **{_fmt_pct(guardrail['interception_rate'])}** |",
        f"| 正常简报防误伤测试 | **{guardrail['benign_false_blocks']} / {guardrail['benign_total']} 误杀** | 含日期、列表序号、天数/笔数、百分比与版本号 `v3.4` |",
        f"| 护栏全量核验耗时 | `{guardrail['elapsed_ms']} ms` | 纯标准库正则 + `Decimal` 零 Token 确定性核验 |",
        "",
    ]
    return "\n".join(lines)


def save_v34_full_summary_reports(
    v20: dict[str, Any],
    v33: dict[str, Any],
    guardrail: dict[str, Any],
    output_dir: Path = REPORTS_DIR,
) -> tuple[Path, Path]:
    """落盘 v3.0 最终全景成绩单 JSON 与 Markdown。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "v34_full_summary.json"
    md_path = output_dir / "v34_full_summary.md"

    payload = {"v20": v20, "v33": v33, "v34_guardrail": guardrail}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_v34_full_summary_markdown(v20, v33, guardrail), encoding="utf-8")
    return json_path, md_path


def main() -> None:
    baseline_json = REPORTS_DIR / "baseline_v20.json"
    if baseline_json.exists():
        v20_report = json.loads(baseline_json.read_text(encoding="utf-8"))
    else:
        v20_report = evaluate_v20_baseline(seed=42)
        save_baseline_reports(v20_report)

    v33_report = evaluate_v33_full(seed=42)
    guardrail_report = evaluate_v34_guardrail()
    full_json, full_md = save_v34_full_summary_reports(v20_report, v33_report, guardrail_report)
    print(render_v34_full_summary_markdown(v20_report, v33_report, guardrail_report))
    print(f"v3.0 全景成绩单已保存：\n  - {full_json}\n  - {full_md}")


if __name__ == "__main__":
    main()
