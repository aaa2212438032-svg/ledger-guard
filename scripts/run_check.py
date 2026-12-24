"""LedgerGuard v0.1 极简运行入口：清洗体检 + 重复报销排查。"""

from __future__ import annotations

import sys
from pathlib import Path

# 把项目根目录加入模块搜索路径，确保直接运行脚本时能找到 src 包
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.cleaner import load_and_clean_csv
from src.rules import detect_duplicate_claims

DEFAULT_CSV_PATH = PROJECT_ROOT / "data" / "sample_expenses.csv"


def main() -> None:
    clean_records, dirty_records = load_and_clean_csv(DEFAULT_CSV_PATH)
    total_count = len(clean_records) + len(dirty_records)
    duplicate_alerts = detect_duplicate_claims(clean_records)

    print("=" * 68)
    print("LedgerGuard v0.1 费用流水排查报告")
    print("=" * 68)
    print(f"扫描文件: {DEFAULT_CSV_PATH}")
    print(f"总记录数: {total_count} 条")
    print(f"合法记录: {len(clean_records)} 条")
    print(f"脏数据记录: {len(dirty_records)} 条（已安全隔离，未影响整体排查）")
    print(f"疑似重复报销: {len(duplicate_alerts)} 组")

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

    print("\n--- 二、抓出的疑似重复报销 ---")
    if not duplicate_alerts:
        print("（无）")
    else:
        for idx, alert in enumerate(duplicate_alerts, start=1):
            fp = alert["fingerprint"]
            vouchers = "、".join(alert["voucher_ids"])
            rows = "、".join(f"第{r}行" for r in alert["row_numbers"])
            print(
                f"  - [组 {idx}] 日期: {fp['expense_date']} | 供应商: {fp['vendor']} | "
                f"金额: {fp['amount']:.2f} | 重复 {alert['count']} 次 | "
                f"凭证号: {vouchers} | 行号: {rows}"
            )

    print("=" * 68)


if __name__ == "__main__":
    main()
