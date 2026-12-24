"""LedgerGuard v0.1.2 运行入口：脏数据隔离 + 3 条审计规则完整排查报告。"""

from __future__ import annotations

import sys
from pathlib import Path

# 把项目根目录加入模块搜索路径，确保直接运行脚本时能找到 src 包
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cleaner import load_and_clean_csv
from src.rules import (
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_split_approvals,
)

DEFAULT_CSV_PATH = PROJECT_ROOT / "data" / "sample_expenses.csv"


def main() -> None:
    clean_records, dirty_records = load_and_clean_csv(DEFAULT_CSV_PATH)
    total_count = len(clean_records) + len(dirty_records)

    duplicate_alerts = detect_duplicate_claims(clean_records)
    split_alerts = detect_split_approvals(clean_records)
    outlier_alerts = detect_amount_outliers(clean_records)

    print("=" * 76)
    print("LedgerGuard v0.1.2 费用流水排查报告")
    print("=" * 76)
    print(f"扫描文件: {DEFAULT_CSV_PATH}")
    print(f"总记录数: {total_count} 条 | 合法记录: {len(clean_records)} 条 | 脏数据隔离: {len(dirty_records)} 条")
    print(
        f"规则命中汇总: 重复报销 {len(duplicate_alerts)} 组 | "
        f"疑似拆单 {len(split_alerts)} 组 | "
        f"大额异常尖峰 {len(outlier_alerts)} 笔"
    )

    print("\n--- 一、拦截的脏数据明细 ---")
    if not dirty_records:
        print("（无）")
    else:
        for item in dirty_records:
            reason_text = "；".join(item["reasons"])
            print(
                f"  - 第 {item['row_number']:>3d} 行 | 凭证号: {item['voucher_id']} | "
                f"原因: {reason_text}"
            )

    print("\n--- 二、规则 1：疑似重复报销 ---")
    if not duplicate_alerts:
        print("（无）")
    else:
        for idx, alert in enumerate(duplicate_alerts, start=1):
            fp = alert["fingerprint"]
            vouchers = "、".join(alert["voucher_ids"])
            rows = "、".join(f"第{r}行" for r in alert["row_numbers"])
            print(
                f"  - [组 {idx}] {fp['expense_date']} | {fp['vendor']} | "
                f"金额: {fp['amount']:.2f} | 重复 {alert['count']} 次 | "
                f"凭证号: {vouchers} | 行号: {rows}"
            )

    print("\n--- 三、规则 2：疑似拆单绕过审批线（5000 元） ---")
    if not split_alerts:
        print("（无）")
    else:
        for idx, alert in enumerate(split_alerts, start=1):
            grp = alert["group"]
            vouchers = "、".join(alert["voucher_ids"])
            rows = "、".join(f"第{r}行" for r in alert["row_numbers"])
            print(
                f"  - [组 {idx}] {grp['expense_date']} | {grp['department']} | {grp['vendor']} | "
                f"{alert['count']} 笔合计: {alert['total_amount']:.2f}（阈值 {alert['threshold']:.2f}） | "
                f"凭证号: {vouchers} | 行号: {rows}"
            )

    print("\n--- 四、规则 3：IQR 大额异常尖峰（按费用类别） ---")
    if not outlier_alerts:
        print("（无）")
    else:
        for item in outlier_alerts:
            print(
                f"  - 第 {item['row_number']:>3d} 行 | 凭证号: {item['voucher_id']} | "
                f"{item['category']} | {item['vendor']} | "
                f"金额: {item['amount']:.2f} > 上边缘 {item['upper_bound']:.2f} "
                f"(Q1={item['q1']:.2f}, Q3={item['q3']:.2f}, IQR={item['iqr']:.2f})"
            )

    print("=" * 76)


if __name__ == "__main__":
    main()
