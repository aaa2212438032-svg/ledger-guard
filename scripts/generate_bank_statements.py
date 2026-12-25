"""生成配套的外部银行对账单演示数据（data/sample_bank_statements.csv）。

基于当前的 data/sample_expenses.csv，真实构造 5 类银企对账审计场景：
1. 正常付款完全匹配：约 60% 带 ref_voucher_id 精准匹配，约 40% 留空且银行扣款延后 T+1~T+2 天模拟清算延迟；
2. 重复报销单据在银行侧仅实际付款 1 次：使多报的那笔自然暴露为「有账无银（BOOK_ONLY）」；
3. 额外留出 3 笔未付款/疑似虚构账面记录：「有账无银（BOOK_ONLY）」；
4. 埋入 2 笔带相同 ref_voucher_id 但银行实付金额与账面不一致的记录：「金额不符（AMOUNT_MISMATCH）」；
5. 埋入 3 笔账面不存在的银行划出记录：「有银无账（BANK_ONLY）」。
"""

from __future__ import annotations

import csv
import random
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

RANDOM_SEED = 202604
PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_EXPENSES_CSV = PROJECT_ROOT / "data" / "sample_expenses.csv"
OUTPUT_BANK_CSV = PROJECT_ROOT / "data" / "sample_bank_statements.csv"

BANK_FIELDNAMES = [
    "bank_tx_id",
    "tx_date",
    "counterparty",
    "amount",
    "ref_voucher_id",
    "memo",
]


def _parse_valid_expenses(csv_path: Path) -> list[dict[str, str]]:
    """读取账面报销 CSV，跳过金额为空或 <= 0 的脏数据行。"""
    valid_rows: list[dict[str, str]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_amt = (row.get("amount") or "").strip()
            if not raw_amt:
                continue
            try:
                amt = Decimal(raw_amt)
            except InvalidOperation:
                continue
            if amt <= 0:
                continue
            valid_rows.append(
                {
                    "voucher_id": (row.get("voucher_id") or "").strip(),
                    "expense_date": (row.get("expense_date") or "").strip(),
                    "department": (row.get("department") or "").strip(),
                    "category": (row.get("category") or "").strip(),
                    "vendor": (row.get("vendor") or "").strip(),
                    "amount": f"{amt:.2f}",
                    "note": (row.get("note") or "").strip(),
                }
            )
    return valid_rows


def main() -> None:
    if not INPUT_EXPENSES_CSV.exists():
        raise FileNotFoundError(f"未找到账面样本文件：{INPUT_EXPENSES_CSV}")

    rng = random.Random(RANDOM_SEED)
    expenses = _parse_valid_expenses(INPUT_EXPENSES_CSV)

    # 1. 识别完全重复的报销组（同日期、同供应商、同金额）
    dup_groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for rec in expenses:
        key = (rec["expense_date"], rec["vendor"], rec["amount"])
        dup_groups[key].append(rec)

    skip_dup_vouchers: set[str] = set()
    dup_kept_vouchers: set[str] = set()
    for recs in dup_groups.values():
        if len(recs) >= 2:
            dup_kept_vouchers.add(recs[0]["voucher_id"])
            for extra in recs[1:]:
                skip_dup_vouchers.add(extra["voucher_id"])

    # 从非重复、非极端尖峰的常规记录中挑出 2 笔做金额不符、3 笔做额外有账无银
    normal_candidates = [
        r
        for r in expenses
        if r["voucher_id"] not in skip_dup_vouchers
        and r["voucher_id"] not in dup_kept_vouchers
        and Decimal("300.00") <= Decimal(r["amount"]) <= Decimal("2000.00")
    ]
    rng.shuffle(normal_candidates)

    mismatch_targets = {
        normal_candidates[0]["voucher_id"]: Decimal("85.50"),   # 银行多付 85.50 元
        normal_candidates[1]["voucher_id"]: Decimal("-120.00"),  # 银行少付 120.00 元
    }
    extra_book_only_vouchers = {
        normal_candidates[2]["voucher_id"],
        normal_candidates[3]["voucher_id"],
        normal_candidates[4]["voucher_id"],
    }

    bank_records: list[dict[str, str]] = []
    report = {
        "matched_exact": 0,
        "matched_delay": 0,
        "dup_unpaid": [],
        "extra_book_only": [],
        "mismatch": [],
        "bank_only": [],
    }

    for rec in expenses:
        vid = rec["voucher_id"]
        exp_date = date.fromisoformat(rec["expense_date"])
        amt = Decimal(rec["amount"])

        # 场景 2：重复报销多报的那笔，银行不付款 -> BOOK_ONLY
        if vid in skip_dup_vouchers:
            report["dup_unpaid"].append(f"{vid} ({rec['expense_date']} {rec['vendor']} ¥{amt:.2f})")
            continue

        # 场景 3：额外 3 笔未付款/疑似虚构账面记录 -> BOOK_ONLY
        if vid in extra_book_only_vouchers:
            report["extra_book_only"].append(f"{vid} ({rec['expense_date']} {rec['vendor']} ¥{amt:.2f})")
            continue

        # 场景 4：2 笔凭证号一致但银行实付金额不符 -> AMOUNT_MISMATCH
        if vid in mismatch_targets:
            delta = mismatch_targets[vid]
            bank_amt = (amt + delta).quantize(Decimal("0.01"))
            tx_date = (exp_date + timedelta(days=1)).isoformat()
            bank_records.append(
                {
                    "tx_date": tx_date,
                    "counterparty": rec["vendor"],
                    "amount": f"{bank_amt:.2f}",
                    "ref_voucher_id": vid,
                    "memo": f"网银汇款-{rec['note']}（实付金额与报销单有差异）",
                }
            )
            report["mismatch"].append(
                f"{vid} ({rec['vendor']} 账面 ¥{amt:.2f} vs 银行 ¥{bank_amt:.2f})"
            )
            continue

        # 场景 1：正常匹配（约 60% 带凭证号，约 40% 留空且 T+1~T+2 清算延迟）
        if vid in dup_kept_vouchers or rng.random() < 0.60:
            delay_days = rng.choice([0, 1])
            tx_date = (exp_date + timedelta(days=delay_days)).isoformat()
            bank_records.append(
                {
                    "tx_date": tx_date,
                    "counterparty": rec["vendor"],
                    "amount": f"{amt:.2f}",
                    "ref_voucher_id": vid,
                    "memo": f"对公转账-{rec['note']}",
                }
            )
            report["matched_exact"] += 1
        else:
            delay_days = rng.choice([1, 2])
            tx_date = (exp_date + timedelta(days=delay_days)).isoformat()
            bank_records.append(
                {
                    "tx_date": tx_date,
                    "counterparty": rec["vendor"],
                    "amount": f"{amt:.2f}",
                    "ref_voucher_id": "",
                    "memo": f"银联代付清算（T+{delay_days}）-{rec['vendor']}",
                }
            )
            report["matched_delay"] += 1

    # 场景 5：3 笔账面不存在的银行划出记录 -> BANK_ONLY
    bank_only_specs = [
        ("2026-01-25", "某高档会所餐饮", "4680.00", "夜间POS刷卡支出（未见报销凭证）"),
        ("2026-02-20", "招商银行账户管理", "150.00", "对公网银跨行汇款手续费（漏记账）"),
        ("2026-03-18", "未知个人账户-张某", "3200.00", "疑似账外私户转款（无对应账面记录）"),
    ]
    for tx_date, counterparty, amt_str, memo in bank_only_specs:
        bank_records.append(
            {
                "tx_date": tx_date,
                "counterparty": counterparty,
                "amount": amt_str,
                "ref_voucher_id": "",
                "memo": memo,
            }
        )
        report["bank_only"].append(f"{tx_date} {counterparty} ¥{amt_str} ({memo})")

    bank_records.sort(key=lambda r: (r["tx_date"], r["counterparty"], r["amount"]))

    OUTPUT_BANK_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_BANK_CSV.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=BANK_FIELDNAMES)
        writer.writeheader()
        for idx, rec in enumerate(bank_records, start=1):
            writer.writerow(
                {
                    "bank_tx_id": f"BNK2026-{idx:04d}",
                    "tx_date": rec["tx_date"],
                    "counterparty": rec["counterparty"],
                    "amount": rec["amount"],
                    "ref_voucher_id": rec["ref_voucher_id"],
                    "memo": rec["memo"],
                }
            )

    print("=" * 72)
    print(f"已生成配套银行对账单：{OUTPUT_BANK_CSV}（共 {len(bank_records)} 笔）")
    print("=" * 72)
    print(f"- 正常匹配（带凭证号）：{report['matched_exact']} 笔")
    print(f"- 正常匹配（无凭证号 + T+1~T+2 延迟）：{report['matched_delay']} 笔")
    print(f"- 重复报销未重复付款（自然暴露为有账无银）：{len(report['dup_unpaid'])} 笔")
    for line in report["dup_unpaid"]:
        print(f"    * {line}")
    print(f"- 额外未付款/疑似虚构账面（有账无银）：{len(report['extra_book_only'])} 笔")
    for line in report["extra_book_only"]:
        print(f"    * {line}")
    print(f"- 凭证号一致但金额不符：{len(report['mismatch'])} 笔")
    for line in report["mismatch"]:
        print(f"    * {line}")
    print(f"- 账外银行划出（有银无账）：{len(report['bank_only'])} 笔")
    for line in report["bank_only"]:
        print(f"    * {line}")
    print("=" * 72)


if __name__ == "__main__":
    main()
