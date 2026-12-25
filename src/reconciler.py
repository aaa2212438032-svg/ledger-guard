"""银企对账纯逻辑引擎（v2.2）：只使用 Python 标准库，全链路 Decimal / 整数分精确核算。

核心对账算法（严格 1 对 1 核销 + 财务勾稽恒等式校验）：
1. 第一轮强匹配（ref_voucher_id == voucher_id）：
   - 金额相等 -> MATCHED（凭证号精准匹配）
   - 金额不等 -> AMOUNT_MISMATCH（凭证号匹配但金额不符，diff_cents = book - bank）
2. 第二轮容差匹配（未匹配记录按 (对手方, amount_cents) 哈希分组）：
   - 在 abs((bank_date - expense_date).days) <= date_tolerance_days 内选取日期差最小者进行 1 对 1 核销
   - 归入 MATCHED（对手方+金额+日期容差匹配）
3. 收尾差异归类：
   - 账面剩余 -> BOOK_ONLY（有账无银）
   - 银行剩余 -> BANK_ONLY（有银无账）
4. 财务勾稽恒等式自检：
   - 账面恒等式：matched_amount + mismatch_book_amount + book_only_amount == book_total
   - 银行恒等式：matched_amount + mismatch_bank_amount + bank_only_amount == bank_total
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

CENT_FACTOR = Decimal("100")
CENT_QUANT = Decimal("0.01")


def _to_cents(amount: Decimal | int | str) -> int:
    if isinstance(amount, int):
        return amount
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int(dec.quantize(CENT_QUANT, rounding=ROUND_HALF_UP) * CENT_FACTOR)


def _cents_to_yuan(cents: int) -> Decimal:
    return (Decimal(cents) / CENT_FACTOR).quantize(CENT_QUANT)


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value.strip())


def parse_bank_statements_csv(
    file_path: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """容错解析银行流水 CSV（utf-8-sig），分离合法记录与脏数据，绝不因单行异常崩溃。"""
    path = Path(file_path)
    clean_bank_txs: list[dict[str, Any]] = []
    dirty_bank_txs: list[dict[str, Any]] = []

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row_number, raw_row in enumerate(reader, start=2):
            bank_tx_id = (raw_row.get("bank_tx_id") or "").strip()
            tx_date = (raw_row.get("tx_date") or "").strip()
            counterparty = (raw_row.get("counterparty") or "").strip()
            raw_amount = (raw_row.get("amount") or "").strip()
            ref_voucher_id = (raw_row.get("ref_voucher_id") or "").strip()
            memo = (raw_row.get("memo") or "").strip()

            reasons: list[str] = []
            if not bank_tx_id:
                reasons.append("银行流水号为空")
            if not counterparty:
                reasons.append("对手方名称为空")

            if not tx_date:
                reasons.append("交易日期为空")
            else:
                try:
                    _parse_iso_date(tx_date)
                except ValueError:
                    reasons.append(f"交易日期格式非法（{tx_date}）")

            parsed_amount: Decimal | None = None
            if not raw_amount:
                reasons.append("金额缺失")
            else:
                try:
                    amt = Decimal(raw_amount)
                    if not amt.is_finite():
                        reasons.append("金额非有效数字")
                    elif amt <= 0:
                        reasons.append(f"金额小于等于 0（{raw_amount}）")
                    else:
                        parsed_amount = amt.quantize(CENT_QUANT, rounding=ROUND_HALF_UP)
                except InvalidOperation:
                    reasons.append(f"金额非数字（{raw_amount}）")

            if reasons or parsed_amount is None:
                dirty_bank_txs.append(
                    {
                        "row_number": row_number,
                        "bank_tx_id": bank_tx_id,
                        "reasons": reasons,
                    }
                )
                continue

            clean_bank_txs.append(
                {
                    "row_number": row_number,
                    "bank_tx_id": bank_tx_id,
                    "tx_date": tx_date,
                    "counterparty": counterparty,
                    "amount": parsed_amount,
                    "amount_cents": _to_cents(parsed_amount),
                    "ref_voucher_id": ref_voucher_id,
                    "memo": memo,
                }
            )

    return clean_bank_txs, dirty_bank_txs


def _extract_cents(record: dict[str, Any]) -> int:
    if "amount_cents" in record and record["amount_cents"] is not None:
        return int(record["amount_cents"])
    return _to_cents(record["amount"])


def reconcile_ledger_and_bank(
    expenses: list[dict[str, Any]],
    bank_txs: list[dict[str, Any]],
    date_tolerance_days: int = 3,
) -> dict[str, Any]:
    """执行两轮 1 对 1 银企对账，并校验双方财务勾稽恒等式。"""
    if date_tolerance_days < 0:
        raise ValueError("date_tolerance_days 不能小于 0")

    exp_cents_list = [_extract_cents(e) for e in expenses]
    bank_cents_list = [_extract_cents(b) for b in bank_txs]

    matched_exp_indices: set[int] = set()
    matched_bank_indices: set[int] = set()
    items: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 第一轮：凭证号强匹配（ref_voucher_id == voucher_id，严格 1 对 1 核销）
    # ------------------------------------------------------------------
    voucher_to_exp_indices: dict[str, list[int]] = defaultdict(list)
    for exp_idx, exp in enumerate(expenses):
        vid = str(exp.get("voucher_id") or "").strip()
        if vid:
            voucher_to_exp_indices[vid].append(exp_idx)

    for bank_idx, bank in enumerate(bank_txs):
        ref_vid = str(bank.get("ref_voucher_id") or "").strip()
        if not ref_vid:
            continue
        candidate_list = voucher_to_exp_indices.get(ref_vid)
        if not candidate_list:
            continue

        # 取出第一个尚未被核销的账面记录（1 对 1 消费）
        exp_idx: int | None = None
        while candidate_list:
            idx = candidate_list.pop(0)
            if idx not in matched_exp_indices:
                exp_idx = idx
                break
        if exp_idx is None:
            continue

        matched_exp_indices.add(exp_idx)
        matched_bank_indices.add(bank_idx)

        exp = expenses[exp_idx]
        e_cents = exp_cents_list[exp_idx]
        b_cents = bank_cents_list[bank_idx]
        diff_cents = e_cents - b_cents

        if diff_cents == 0:
            status = "MATCHED"
            note = "凭证号精准匹配"
        else:
            status = "AMOUNT_MISMATCH"
            direction = "多" if diff_cents > 0 else "少"
            note = f"凭证号匹配但金额不符（账面比银行{direction} {abs(_cents_to_yuan(diff_cents)):.2f} 元）"

        items.append(
            {
                "match_status": status,
                "expense_id": exp.get("id"),
                "bank_statement_id": bank.get("id"),
                "bank_tx_index": bank_idx,
                "voucher_id": str(exp.get("voucher_id") or ""),
                "expense_date": str(exp.get("expense_date") or ""),
                "department": str(exp.get("department") or ""),
                "vendor": str(exp.get("vendor") or ""),
                "bank_tx_id": str(bank.get("bank_tx_id") or ""),
                "tx_date": str(bank.get("tx_date") or ""),
                "counterparty": str(bank.get("counterparty") or ""),
                "ref_voucher_id": ref_vid,
                "book_amount_cents": e_cents,
                "book_amount": _cents_to_yuan(e_cents),
                "bank_amount_cents": b_cents,
                "bank_amount": _cents_to_yuan(b_cents),
                "diff_cents": diff_cents,
                "diff_amount": _cents_to_yuan(diff_cents),
                "match_note": note,
            }
        )

    # ------------------------------------------------------------------
    # 第二轮：容差匹配（未匹配记录按 (对手方, amount_cents) 哈希分组 + 最小日期差 1 对 1 核销）
    # ------------------------------------------------------------------
    bank_buckets: dict[tuple[str, int], list[int]] = defaultdict(list)
    for bank_idx, bank in enumerate(bank_txs):
        if bank_idx in matched_bank_indices:
            continue
        key = (str(bank.get("counterparty") or "").strip(), bank_cents_list[bank_idx])
        bank_buckets[key].append(bank_idx)

    unmatched_exp_indices = [i for i in range(len(expenses)) if i not in matched_exp_indices]
    unmatched_exp_indices.sort(
        key=lambda i: (str(expenses[i].get("expense_date") or ""), int(expenses[i].get("row_number", i)))
    )

    for exp_idx in unmatched_exp_indices:
        exp = expenses[exp_idx]
        e_cents = exp_cents_list[exp_idx]
        vendor = str(exp.get("vendor") or "").strip()
        bucket = bank_buckets.get((vendor, e_cents))
        if not bucket:
            continue

        exp_date = _parse_iso_date(str(exp.get("expense_date") or ""))
        best_bank_idx: int | None = None
        best_day_diff: int | None = None

        for bank_idx in bucket:
            if bank_idx in matched_bank_indices:
                continue
            bank_date = _parse_iso_date(str(bank_txs[bank_idx].get("tx_date") or ""))
            day_diff = abs((bank_date - exp_date).days)
            if day_diff <= date_tolerance_days:
                if best_day_diff is None or day_diff < best_day_diff:
                    best_day_diff = day_diff
                    best_bank_idx = bank_idx

        if best_bank_idx is None or best_day_diff is None:
            continue

        matched_exp_indices.add(exp_idx)
        matched_bank_indices.add(best_bank_idx)
        bank = bank_txs[best_bank_idx]
        b_cents = bank_cents_list[best_bank_idx]

        items.append(
            {
                "match_status": "MATCHED",
                "expense_id": exp.get("id"),
                "bank_statement_id": bank.get("id"),
                "bank_tx_index": best_bank_idx,
                "voucher_id": str(exp.get("voucher_id") or ""),
                "expense_date": str(exp.get("expense_date") or ""),
                "department": str(exp.get("department") or ""),
                "vendor": vendor,
                "bank_tx_id": str(bank.get("bank_tx_id") or ""),
                "tx_date": str(bank.get("tx_date") or ""),
                "counterparty": str(bank.get("counterparty") or ""),
                "ref_voucher_id": str(bank.get("ref_voucher_id") or ""),
                "book_amount_cents": e_cents,
                "book_amount": _cents_to_yuan(e_cents),
                "bank_amount_cents": b_cents,
                "bank_amount": _cents_to_yuan(b_cents),
                "diff_cents": 0,
                "diff_amount": _cents_to_yuan(0),
                "match_note": f"对手方+金额+日期容差匹配（相差 {best_day_diff} 天）",
            }
        )

    # ------------------------------------------------------------------
    # 第三轮：收尾差异归类（BOOK_ONLY / BANK_ONLY）
    # ------------------------------------------------------------------
    for exp_idx, exp in enumerate(expenses):
        if exp_idx in matched_exp_indices:
            continue
        e_cents = exp_cents_list[exp_idx]
        items.append(
            {
                "match_status": "BOOK_ONLY",
                "expense_id": exp.get("id"),
                "bank_statement_id": None,
                "bank_tx_index": None,
                "voucher_id": str(exp.get("voucher_id") or ""),
                "expense_date": str(exp.get("expense_date") or ""),
                "department": str(exp.get("department") or ""),
                "vendor": str(exp.get("vendor") or ""),
                "bank_tx_id": None,
                "tx_date": None,
                "counterparty": None,
                "ref_voucher_id": None,
                "book_amount_cents": e_cents,
                "book_amount": _cents_to_yuan(e_cents),
                "bank_amount_cents": 0,
                "bank_amount": _cents_to_yuan(0),
                "diff_cents": e_cents,
                "diff_amount": _cents_to_yuan(e_cents),
                "match_note": "有账无银（账面已记账但银行未见对应付款）",
            }
        )

    for bank_idx, bank in enumerate(bank_txs):
        if bank_idx in matched_bank_indices:
            continue
        b_cents = bank_cents_list[bank_idx]
        items.append(
            {
                "match_status": "BANK_ONLY",
                "expense_id": None,
                "bank_statement_id": bank.get("id"),
                "bank_tx_index": bank_idx,
                "voucher_id": None,
                "expense_date": None,
                "department": None,
                "vendor": None,
                "bank_tx_id": str(bank.get("bank_tx_id") or ""),
                "tx_date": str(bank.get("tx_date") or ""),
                "counterparty": str(bank.get("counterparty") or ""),
                "ref_voucher_id": str(bank.get("ref_voucher_id") or ""),
                "book_amount_cents": 0,
                "book_amount": _cents_to_yuan(0),
                "bank_amount_cents": b_cents,
                "bank_amount": _cents_to_yuan(b_cents),
                "diff_cents": -b_cents,
                "diff_amount": _cents_to_yuan(-b_cents),
                "match_note": "有银无账（银行已划出但账面无对应报销记录）",
            }
        )

    # ------------------------------------------------------------------
    # 第四步：财务勾稽恒等式自检与汇总统计
    # ------------------------------------------------------------------
    book_total_cents = sum(exp_cents_list)
    bank_total_cents = sum(bank_cents_list)

    matched_items = [it for it in items if it["match_status"] == "MATCHED"]
    mismatch_items = [it for it in items if it["match_status"] == "AMOUNT_MISMATCH"]
    book_only_items = [it for it in items if it["match_status"] == "BOOK_ONLY"]
    bank_only_items = [it for it in items if it["match_status"] == "BANK_ONLY"]

    matched_amount_cents = sum(it["book_amount_cents"] for it in matched_items)
    mismatch_book_cents = sum(it["book_amount_cents"] for it in mismatch_items)
    mismatch_bank_cents = sum(it["bank_amount_cents"] for it in mismatch_items)
    book_only_amount_cents = sum(it["book_amount_cents"] for it in book_only_items)
    bank_only_amount_cents = sum(it["bank_amount_cents"] for it in bank_only_items)
    net_diff_cents = book_total_cents - bank_total_cents

    book_balanced = (
        matched_amount_cents + mismatch_book_cents + book_only_amount_cents == book_total_cents
    )
    bank_balanced = (
        matched_amount_cents + mismatch_bank_cents + bank_only_amount_cents == bank_total_cents
    )
    diff_balanced = sum(it["diff_cents"] for it in items) == net_diff_cents
    is_balanced = bool(book_balanced and bank_balanced and diff_balanced)
    assert is_balanced, "银企对账财务勾稽恒等式校验失败"

    if len(expenses) > 0:
        match_rate = round(len(matched_items) / len(expenses) * 100.0, 2)
    else:
        match_rate = 100.0 if len(bank_txs) == 0 else 0.0

    summary = {
        "book_total_cents": book_total_cents,
        "book_total": _cents_to_yuan(book_total_cents),
        "bank_total_cents": bank_total_cents,
        "bank_total": _cents_to_yuan(bank_total_cents),
        "net_diff_cents": net_diff_cents,
        "net_diff": _cents_to_yuan(net_diff_cents),
        "matched_count": len(matched_items),
        "matched_amount_cents": matched_amount_cents,
        "matched_amount": _cents_to_yuan(matched_amount_cents),
        "mismatch_count": len(mismatch_items),
        "book_only_count": len(book_only_items),
        "book_only_amount_cents": book_only_amount_cents,
        "book_only_amount": _cents_to_yuan(book_only_amount_cents),
        "bank_only_count": len(bank_only_items),
        "bank_only_amount_cents": bank_only_amount_cents,
        "bank_only_amount": _cents_to_yuan(bank_only_amount_cents),
        "match_rate": match_rate,
        "is_balanced": is_balanced,
    }

    return {"summary": summary, "items": items}
