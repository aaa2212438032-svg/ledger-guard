"""银企对账纯逻辑引擎（v3.3）：只使用 Python 标准库，全链路 Decimal / 整数分精确核算。

核心 4 轮分层核销算法（高置信度优先消耗 + 财务勾稽恒等式校验）：
1. 第 1 轮（凭证号强匹配，ref_voucher_id == voucher_id，1 对 1）：
   - diff_cents == 0 -> MATCHED（凭证号精准匹配）
   - 0 < abs(diff_cents) <= fee_tolerance_cents -> MATCHED（含小额手续费尾差）
   - abs(diff_cents) > fee_tolerance_cents -> AMOUNT_MISMATCH
2. 第 2 轮（1 对 1 容差精确匹配）：
   - 按 (规范对手方, amount_cents) 哈希匹配，在 date_tolerance_days 内选日期差最小者 -> MATCHED
3. 第 3 轮（1 对 1 小额手续费尾差匹配，仅当 fee_tolerance_cents > 0 时执行）：
   - 同规范对手方 + 日期容差内，寻 0 < abs(diff_cents) <= fee_tolerance_cents 最近配对 -> MATCHED
4. 第 4 轮（N 对 1 合并付款受限子集和核销，仅当 enable_consolidated_matching=True 时执行）：
   - 同规范对手方 + 日期容差内，候选上限 25 条 + 金额降序后缀和剪枝 DFS（2 <= k <= max_bundle_size）
   - 前 N-1 条按账面额分摊银行实付，第 N 条承接剩余尾差，确保 SUM(bank_amount_cents) == B.amount_cents
5. 收尾差异归类（BOOK_ONLY / BANK_ONLY）与双边财务勾稽恒等式自检。
"""

from __future__ import annotations

import csv
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from src.normalizer import normalize_vendor_name

CENT_FACTOR = Decimal("100")
CENT_QUANT = Decimal("0.01")
_MAX_SUBSET_CANDIDATES = 25
_MAX_DFS_NODES = 50_000
DEFAULT_VAT_RATES: tuple[Decimal, ...] = (
    Decimal("0.01"),
    Decimal("0.03"),
    Decimal("0.06"),
    Decimal("0.09"),
    Decimal("0.13"),
)
_VAT_ROUNDING_TOLERANCE_CENTS = 1


def _match_vat_rate(
    book_cents: int,
    bank_cents: int,
    tax_rates: tuple[Decimal, ...] = DEFAULT_VAT_RATES,
) -> tuple[Decimal, int, int] | None:
    """校验银行实付是否为账面不含税金额叠加标准增值税率后的价税合计。

    仅当 bank_cents > book_cents > 0 时触发，允许 ±1 分四舍五入尾差。
    命中返回 (vat_rate, tax_cents, residual_cents)，未命中返回 None。
    """
    if book_cents <= 0 or bank_cents <= book_cents:
        return None
    book_yuan = _cents_to_yuan(book_cents)
    best: tuple[int, Decimal, int] | None = None  # (residual, rate, tax_cents)
    for rate in tax_rates:
        expected_bank_cents = _to_cents(book_yuan * (Decimal("1") + rate))
        residual = abs(bank_cents - expected_bank_cents)
        if residual <= _VAT_ROUNDING_TOLERANCE_CENTS:
            cand = (residual, rate, bank_cents - book_cents)
            if best is None or cand[0] < best[0]:
                best = cand
    if best is None:
        return None
    return best[1], best[2], best[0]


def _to_cents(amount: Decimal | int | str) -> int:
    if isinstance(amount, int):
        return amount
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int(dec.quantize(CENT_QUANT, rounding=ROUND_HALF_UP) * CENT_FACTOR)


def _cents_to_yuan(cents: int) -> Decimal:
    return (Decimal(cents) / CENT_FACTOR).quantize(CENT_QUANT)


def _parse_iso_date(value: str) -> date:
    return date.fromisoformat(value.strip())


# 常见中文网银/银行流水表头别名映射（不破坏原英文标准表头）
_BANK_HEADER_ALIASES: dict[str, str] = {
    "银行流水号": "bank_tx_id",
    "流水号": "bank_tx_id",
    "交易流水号": "bank_tx_id",
    "回单号": "bank_tx_id",
    "交易日期": "tx_date",
    "记账日期": "tx_date",
    "日期": "tx_date",
    "付款日期": "tx_date",
    "往来单位": "counterparty",
    "对方户名": "counterparty",
    "收款方": "counterparty",
    "收款人": "counterparty",
    "对手方": "counterparty",
    "金额": "amount",
    "支出金额": "amount",
    "借方发生额": "amount",
    "交易金额": "amount",
    "实付金额": "amount",
    "关联凭证号": "ref_voucher_id",
    "凭证号": "ref_voucher_id",
    "附言凭证号": "ref_voucher_id",
    "业务编号": "ref_voucher_id",
    "摘要": "memo",
    "用途": "memo",
    "附言": "memo",
    "备注": "memo",
}


def _normalize_bank_row(raw_row: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for k, v in raw_row.items():
        if k is None:
            continue
        std_key = _BANK_HEADER_ALIASES.get(str(k).strip(), str(k).strip())
        normalized[std_key] = v
    return normalized


_MEMO_LABELED_VOUCHER_RE = re.compile(
    r"(?:凭证号|凭证字号|关联凭证|单据编号|报销单号|凭证|单号)\s*[:：#]?\s*([记银现转付收A-Za-z][A-Za-z0-9_-]{2,24})"
)
_MEMO_STANDALONE_VOUCHER_RE = re.compile(
    r"(?<![A-Za-z0-9])([记银现转付收]-\d{4,6}-\d{2,6}|[VvSs]\d{4}-\d{3,6})(?![A-Za-z0-9])"
)


def _extract_ref_voucher_from_memo(memo: str) -> str:
    """从网银附言/用途文本中保守提取内嵌的记账凭证号（防误伤纯日期或普通数字）。"""
    text = str(memo or "").strip()
    if not text:
        return ""
    m = _MEMO_LABELED_VOUCHER_RE.search(text)
    if m:
        return m.group(1).strip()
    m2 = _MEMO_STANDALONE_VOUCHER_RE.search(text)
    if m2:
        return m2.group(1).strip()
    return ""


def _strip_invisible(text: Any) -> str:
    if text is None:
        return ""
    cleaned = str(text).replace("\u00a0", " ")
    return "".join(ch for ch in cleaned if unicodedata.category(ch) != "Cf").strip()


def _clean_bank_raw_rows(
    raw_rows: list[tuple[int, dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """统一校验银行流水行列表，分离合法记录与问题记录（支持中文表头别名与附言凭证号提取）。"""
    clean_bank_txs: list[dict[str, Any]] = []
    dirty_bank_txs: list[dict[str, Any]] = []

    for row_number, orig_row in raw_rows:
        raw_row = _normalize_bank_row(orig_row)
        bank_tx_id = _strip_invisible(raw_row.get("bank_tx_id"))
        tx_date = _strip_invisible(raw_row.get("tx_date"))
        counterparty = _strip_invisible(raw_row.get("counterparty"))
        raw_amount = _strip_invisible(raw_row.get("amount"))
        ref_voucher_id = _strip_invisible(raw_row.get("ref_voucher_id"))
        memo = _strip_invisible(raw_row.get("memo"))
        if not ref_voucher_id and memo:
            ref_voucher_id = _extract_ref_voucher_from_memo(memo)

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


def _format_bank_excel_cell(value: Any) -> str:
    """容错转换银行对账单 Excel 单元格为规范字符串。"""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return str(value)
        if value.is_integer():
            return str(int(value))
        return format(Decimal(str(value)), "f")
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value).strip()


def parse_bank_statements_csv(
    file_path: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """容错解析银行流水 CSV（utf-8-sig），分离合法记录与脏数据，绝不因单行异常崩溃。"""
    path = Path(file_path)
    raw_rows: list[tuple[int, dict[str, Any]]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row_number, raw_row in enumerate(reader, start=2):
            raw_rows.append((row_number, raw_row))
    return _clean_bank_raw_rows(raw_rows)


def parse_bank_statements_excel(
    file_path: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """容错解析银行对账单 Excel（.xlsx）首个工作表，分离合法记录与问题记录。"""
    import openpyxl

    path = Path(file_path)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(rows_iter)
        except StopIteration:
            return _clean_bank_raw_rows([])

        headers = [_format_bank_excel_cell(cell).strip() for cell in header_row]
        raw_rows: list[tuple[int, dict[str, Any]]] = []
        for row_number, values in enumerate(rows_iter, start=2):
            formatted = [_format_bank_excel_cell(v) for v in values]
            if not any(cell.strip() for cell in formatted):
                continue
            row_dict = {
                headers[idx]: (formatted[idx] if idx < len(formatted) else "")
                for idx in range(len(headers))
                if headers[idx]
            }
            raw_rows.append((row_number, row_dict))
    finally:
        wb.close()

    return _clean_bank_raw_rows(raw_rows)


def parse_bank_statements_file(
    file_path: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按文件扩展名统一分发至 CSV 或 Excel 银行对账单解析入口。"""
    suffix = Path(file_path).suffix.lower()
    if suffix == ".xlsx":
        return parse_bank_statements_excel(file_path)
    if suffix == ".csv":
        return parse_bank_statements_csv(file_path)
    raise ValueError(f"不支持的文件格式: {suffix or '<无后缀>'}")


def _extract_cents(record: dict[str, Any]) -> int:
    if "amount_cents" in record and record["amount_cents"] is not None:
        return int(record["amount_cents"])
    return _to_cents(record["amount"])


def _canonical_party(name: str, enable_fuzzy: bool) -> str:
    cleaned = str(name or "").strip()
    if not enable_fuzzy:
        return cleaned
    return normalize_vendor_name(cleaned) or cleaned


def _find_subset_match(
    candidates: list[tuple[int, int]],
    target_cents: int,
    max_bundle_size: int,
    tolerance_cents: int,
) -> list[int] | None:
    """带金额降序与后缀和剪枝的受限 DFS 子集和搜索（2 <= k <= max_bundle_size）。

    参数:
        candidates: 元素为 (exp_idx, amount_cents) 的列表，已按 amount_cents 降序排列。
        target_cents: 银行单笔实付金额（分）。
        max_bundle_size: 单笔银行付款最多核销的报销笔数。
        tolerance_cents: 允许的绝对尾差上限（分），0 表示仅求精确解。
    """
    n = len(candidates)
    if n < 2 or max_bundle_size < 2:
        return None

    # 预计算后缀和用于 O(1) 上界剪枝
    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + candidates[i][1]

    best_indices: list[int] | None = None
    best_diff = tolerance_cents + 1
    nodes_visited = 0
    chosen: list[int] = []

    def dfs(start: int, current_sum: int) -> bool:
        nonlocal best_indices, best_diff, nodes_visited
        nodes_visited += 1
        if nodes_visited > _MAX_DFS_NODES:
            return False

        k = len(chosen)
        if k >= 2:
            diff = abs(current_sum - target_cents)
            if diff <= tolerance_cents and diff < best_diff:
                best_diff = diff
                best_indices = list(chosen)
                if diff == 0:
                    return True  # 找到精确解立即停止

        if k >= max_bundle_size or start >= n:
            return False

        # 下界已超目标 + 容差：后续全为正数，直接剪枝
        if current_sum > target_cents + tolerance_cents:
            return False

        # 剩余全部加上仍达不到目标 - 容差：直接剪枝
        if current_sum + suffix[start] < target_cents - tolerance_cents:
            return False

        rem_slots = max_bundle_size - k
        # 金额降序，最多只能再加 rem_slots 个最大剩余项
        max_possible = current_sum + sum(candidates[j][1] for j in range(start, min(n, start + rem_slots)))
        if max_possible < target_cents - tolerance_cents:
            return False

        for i in range(start, n):
            exp_idx, amt = candidates[i]
            new_sum = current_sum + amt
            if new_sum > target_cents + tolerance_cents:
                continue
            chosen.append(exp_idx)
            if dfs(i + 1, new_sum):
                chosen.pop()
                return True
            chosen.pop()
            if nodes_visited > _MAX_DFS_NODES:
                return False

        return False

    dfs(0, 0)
    return best_indices


def reconcile_ledger_and_bank(
    expenses: list[dict[str, Any]],
    bank_txs: list[dict[str, Any]],
    date_tolerance_days: int = 3,
    fee_tolerance_cents: int = 0,
    enable_consolidated_matching: bool = False,
    max_bundle_size: int = 5,
    enable_fuzzy_counterparty: bool = False,
    enable_tax_rate_matching: bool = False,
    tax_rates: tuple[Decimal, ...] = DEFAULT_VAT_RATES,
    enable_split_payment_matching: bool = False,
) -> dict[str, Any]:
    """执行分层银企核销（含可选增值税价税合计、N 对 1 合并与 1 对 N 分批付款核销），默认参数 100% 向后兼容。"""
    if date_tolerance_days < 0:
        raise ValueError("date_tolerance_days 不能小于 0")
    if fee_tolerance_cents < 0:
        raise ValueError("fee_tolerance_cents 不能小于 0")
    if max_bundle_size < 2:
        raise ValueError("max_bundle_size 不能小于 2")

    exp_cents_list = [_extract_cents(e) for e in expenses]
    bank_cents_list = [_extract_cents(b) for b in bank_txs]
    exp_dates = [_parse_iso_date(str(e.get("expense_date") or "")) for e in expenses]
    bank_dates = [_parse_iso_date(str(b.get("tx_date") or "")) for b in bank_txs]
    exp_parties = [_canonical_party(str(e.get("vendor") or ""), enable_fuzzy_counterparty) for e in expenses]
    bank_parties = [_canonical_party(str(b.get("counterparty") or ""), enable_fuzzy_counterparty) for b in bank_txs]

    matched_exp_indices: set[int] = set()
    matched_bank_indices: set[int] = set()
    items: list[dict[str, Any]] = []
    consolidated_group_count = 0
    split_payment_group_count = 0
    fee_adjusted_count = 0
    tax_adjusted_count = 0

    def _make_pair_item(
        status: str,
        exp_idx: int,
        bank_idx: int,
        book_c: int,
        bank_c: int,
        note: str,
    ) -> dict[str, Any]:
        exp = expenses[exp_idx]
        bank = bank_txs[bank_idx]
        diff_c = book_c - bank_c
        return {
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
            "ref_voucher_id": str(bank.get("ref_voucher_id") or ""),
            "book_amount_cents": book_c,
            "book_amount": _cents_to_yuan(book_c),
            "bank_amount_cents": bank_c,
            "bank_amount": _cents_to_yuan(bank_c),
            "diff_cents": diff_c,
            "diff_amount": _cents_to_yuan(diff_c),
            "match_note": note,
        }

    # ------------------------------------------------------------------
    # 第 1 轮：凭证号强匹配（ref_voucher_id == voucher_id，支持一证多行整证核销 + 1 对 1 回退）
    # ------------------------------------------------------------------
    voucher_to_exp_indices: dict[str, list[int]] = defaultdict(list)
    for exp_idx, exp in enumerate(expenses):
        vid = str(exp.get("voucher_id") or "").strip()
        if vid:
            voucher_to_exp_indices[vid].append(exp_idx)

    for bank_idx, bank in enumerate(bank_txs):
        ref_vid = str(bank.get("ref_voucher_id") or "").strip()
        if not ref_vid:
            extracted_vid = _extract_ref_voucher_from_memo(str(bank.get("memo") or ""))
            if extracted_vid and extracted_vid in voucher_to_exp_indices:
                ref_vid = extracted_vid
        if not ref_vid:
            continue
        raw_candidates = voucher_to_exp_indices.get(ref_vid)
        if not raw_candidates:
            continue
        unmatched_for_vid = [idx for idx in raw_candidates if idx not in matched_exp_indices]
        if not unmatched_for_vid:
            continue

        b_cents = bank_cents_list[bank_idx]

        # 优先判断一证多行整证合并付款核销
        if len(unmatched_for_vid) >= 2:
            sum_book_cents = sum(exp_cents_list[idx] for idx in unmatched_for_vid)
            diff_total = sum_book_cents - b_cents
            whole_matched_kind: str | None = None
            whole_note_suffix = ""

            if diff_total == 0:
                whole_matched_kind = "exact"
            else:
                vat_hit = (
                    _match_vat_rate(sum_book_cents, b_cents, tax_rates)
                    if enable_tax_rate_matching
                    else None
                )
                if vat_hit is not None:
                    vat_rate, tax_cents, _ = vat_hit
                    pct_int = int((vat_rate * Decimal("100")).quantize(Decimal("1")))
                    whole_matched_kind = "vat"
                    whole_note_suffix = f"，含增值税 {pct_int}% 进项税额 {_cents_to_yuan(tax_cents):.2f} 元"
                elif fee_tolerance_cents > 0 and abs(diff_total) <= fee_tolerance_cents:
                    whole_matched_kind = "fee"
                    whole_note_suffix = f"，含小额手续费尾差 {abs(_cents_to_yuan(diff_total)):.2f} 元"

            if whole_matched_kind is not None:
                matched_bank_indices.add(bank_idx)
                for idx in unmatched_for_vid:
                    matched_exp_indices.add(idx)
                if whole_matched_kind == "vat":
                    tax_adjusted_count += 1
                elif whole_matched_kind == "fee":
                    fee_adjusted_count += 1

                n_lines = len(unmatched_for_vid)
                allocated_bank = 0
                for pos, idx in enumerate(unmatched_for_vid):
                    e_c = exp_cents_list[idx]
                    if pos < n_lines - 1:
                        share_bank = e_c
                        allocated_bank += share_bank
                    else:
                        share_bank = b_cents - allocated_bank
                    suffix = whole_note_suffix if pos == n_lines - 1 else ""
                    note = f"凭证号整证核销 ({pos + 1}/{n_lines}，银行总付 ¥{_cents_to_yuan(b_cents):.2f}{suffix})"
                    items.append(_make_pair_item("MATCHED", idx, bank_idx, e_c, share_bank, note))
                continue

        # 单行匹配逻辑（含一证多行但整证合计不匹配时的回退）
        exp_idx = unmatched_for_vid[0]
        matched_exp_indices.add(exp_idx)
        matched_bank_indices.add(bank_idx)

        e_cents = exp_cents_list[exp_idx]
        diff_cents = e_cents - b_cents

        if diff_cents == 0:
            status = "MATCHED"
            note = "凭证号精准匹配"
        else:
            vat_hit = (
                _match_vat_rate(e_cents, b_cents, tax_rates)
                if enable_tax_rate_matching
                else None
            )
            if vat_hit is not None:
                vat_rate, tax_cents, _ = vat_hit
                pct_int = int((vat_rate * Decimal("100")).quantize(Decimal("1")))
                status = "MATCHED"
                tax_adjusted_count += 1
                note = f"凭证号匹配（含增值税 {pct_int}% 进项税额 {_cents_to_yuan(tax_cents):.2f} 元）"
            elif fee_tolerance_cents > 0 and abs(diff_cents) <= fee_tolerance_cents:
                status = "MATCHED"
                fee_adjusted_count += 1
                note = f"凭证号匹配（含小额手续费尾差 {abs(_cents_to_yuan(diff_cents)):.2f} 元）"
            else:
                status = "AMOUNT_MISMATCH"
                direction = "多" if diff_cents > 0 else "少"
                note = f"凭证号匹配但金额不符（账面比银行{direction} {abs(_cents_to_yuan(diff_cents)):.2f} 元）"

        items.append(_make_pair_item(status, exp_idx, bank_idx, e_cents, b_cents, note))

    # ------------------------------------------------------------------
    # 第 2 轮：1 对 1 容差精确匹配（(规范对手方, amount_cents) + 最小日期差）
    # ------------------------------------------------------------------
    bank_buckets: dict[tuple[str, int], list[int]] = defaultdict(list)
    for bank_idx in range(len(bank_txs)):
        if bank_idx in matched_bank_indices:
            continue
        bank_buckets[(bank_parties[bank_idx], bank_cents_list[bank_idx])].append(bank_idx)

    unmatched_exp_indices = [i for i in range(len(expenses)) if i not in matched_exp_indices]
    unmatched_exp_indices.sort(
        key=lambda i: (str(expenses[i].get("expense_date") or ""), int(expenses[i].get("row_number", i)))
    )

    for exp_idx in unmatched_exp_indices:
        e_cents = exp_cents_list[exp_idx]
        bucket = bank_buckets.get((exp_parties[exp_idx], e_cents))
        if not bucket:
            continue

        best_bank_idx: int | None = None
        best_day_diff: int | None = None
        for bank_idx in bucket:
            if bank_idx in matched_bank_indices:
                continue
            day_diff = abs((bank_dates[bank_idx] - exp_dates[exp_idx]).days)
            if day_diff <= date_tolerance_days:
                if best_day_diff is None or day_diff < best_day_diff:
                    best_day_diff = day_diff
                    best_bank_idx = bank_idx

        if best_bank_idx is None or best_day_diff is None:
            continue

        matched_exp_indices.add(exp_idx)
        matched_bank_indices.add(best_bank_idx)
        note = f"对手方+金额+日期容差匹配（相差 {best_day_diff} 天）"
        items.append(
            _make_pair_item("MATCHED", exp_idx, best_bank_idx, e_cents, bank_cents_list[best_bank_idx], note)
        )

    # ------------------------------------------------------------------
    # 第 3 轮：1 对 1 增值税价税合计匹配（优先于手续费容差，仅当 enable_tax_rate_matching=True）
    # ------------------------------------------------------------------
    if enable_tax_rate_matching:
        bank_by_party_vat: dict[str, list[int]] = defaultdict(list)
        for bank_idx in range(len(bank_txs)):
            if bank_idx not in matched_bank_indices:
                bank_by_party_vat[bank_parties[bank_idx]].append(bank_idx)

        rem_exps_vat = [i for i in range(len(expenses)) if i not in matched_exp_indices]
        rem_exps_vat.sort(
            key=lambda i: (str(expenses[i].get("expense_date") or ""), int(expenses[i].get("row_number", i)))
        )

        for exp_idx in rem_exps_vat:
            cands = bank_by_party_vat.get(exp_parties[exp_idx])
            if not cands:
                continue
            e_cents = exp_cents_list[exp_idx]
            best_vat: tuple[int, int, int, Decimal, int] | None = None

            for bank_idx in cands:
                if bank_idx in matched_bank_indices:
                    continue
                day_diff = abs((bank_dates[bank_idx] - exp_dates[exp_idx]).days)
                if day_diff > date_tolerance_days:
                    continue
                vat_hit = _match_vat_rate(e_cents, bank_cents_list[bank_idx], tax_rates)
                if vat_hit is None:
                    continue
                vat_rate, tax_cents, residual = vat_hit
                cand_key = (residual, day_diff, bank_idx, vat_rate, tax_cents)
                if best_vat is None or cand_key[:3] < best_vat[:3]:
                    best_vat = cand_key

            if best_vat is None:
                continue

            _, day_diff, bank_idx, vat_rate, tax_cents = best_vat
            matched_exp_indices.add(exp_idx)
            matched_bank_indices.add(bank_idx)
            tax_adjusted_count += 1
            pct_int = int((vat_rate * Decimal("100")).quantize(Decimal("1")))
            note = (
                f"往来单位+日期容差匹配，含增值税 {pct_int}% 进项税额 "
                f"{_cents_to_yuan(tax_cents):.2f} 元（相差 {day_diff} 天）"
            )
            items.append(
                _make_pair_item("MATCHED", exp_idx, bank_idx, e_cents, bank_cents_list[bank_idx], note)
            )

    # ------------------------------------------------------------------
    # 第 3.5 轮：1 对 1 小额手续费尾差匹配（仅当 fee_tolerance_cents > 0 时执行）
    # ------------------------------------------------------------------
    if fee_tolerance_cents > 0:
        bank_by_party: dict[str, list[int]] = defaultdict(list)
        for bank_idx in range(len(bank_txs)):
            if bank_idx not in matched_bank_indices:
                bank_by_party[bank_parties[bank_idx]].append(bank_idx)

        rem_exps_r3 = [i for i in range(len(expenses)) if i not in matched_exp_indices]
        rem_exps_r3.sort(
            key=lambda i: (str(expenses[i].get("expense_date") or ""), int(expenses[i].get("row_number", i)))
        )

        for exp_idx in rem_exps_r3:
            cands = bank_by_party.get(exp_parties[exp_idx])
            if not cands:
                continue
            e_cents = exp_cents_list[exp_idx]
            best_pair: tuple[int, int, int] | None = None

            for bank_idx in cands:
                if bank_idx in matched_bank_indices:
                    continue
                day_diff = abs((bank_dates[bank_idx] - exp_dates[exp_idx]).days)
                if day_diff > date_tolerance_days:
                    continue
                abs_diff = abs(e_cents - bank_cents_list[bank_idx])
                if 0 < abs_diff <= fee_tolerance_cents:
                    cand_key = (abs_diff, day_diff, bank_idx)
                    if best_pair is None or cand_key < best_pair:
                        best_pair = cand_key

            if best_pair is None:
                continue

            abs_diff, day_diff, bank_idx = best_pair
            matched_exp_indices.add(exp_idx)
            matched_bank_indices.add(bank_idx)
            fee_adjusted_count += 1
            note = (
                f"对手方+日期容差匹配，含小额手续费尾差 "
                f"{_cents_to_yuan(abs_diff):.2f} 元（相差 {day_diff} 天）"
            )
            items.append(
                _make_pair_item("MATCHED", exp_idx, bank_idx, e_cents, bank_cents_list[bank_idx], note)
            )

    # ------------------------------------------------------------------
    # 第 4 轮：N 对 1 合并付款受限子集和匹配（仅当 enable_consolidated_matching=True 时执行）
    # ------------------------------------------------------------------
    if enable_consolidated_matching:
        exp_by_party: dict[str, list[int]] = defaultdict(list)
        for exp_idx in range(len(expenses)):
            if exp_idx not in matched_exp_indices:
                exp_by_party[exp_parties[exp_idx]].append(exp_idx)

        rem_banks = [i for i in range(len(bank_txs)) if i not in matched_bank_indices]
        rem_banks.sort(
            key=lambda i: (str(bank_txs[i].get("tx_date") or ""), int(bank_txs[i].get("row_number", i)))
        )

        for bank_idx in rem_banks:
            if bank_idx in matched_bank_indices:
                continue
            party = bank_parties[bank_idx]
            party_exps = exp_by_party.get(party)
            if not party_exps:
                continue

            b_cents = bank_cents_list[bank_idx]
            b_date = bank_dates[bank_idx]

            # 筛选同对手方、日期容差内、单笔金额严格小于银行总额 + 手续费容差的未匹配报销
            raw_cands: list[tuple[int, int, int]] = []  # (day_diff, exp_idx, exp_cents)
            for exp_idx in party_exps:
                if exp_idx in matched_exp_indices:
                    continue
                day_diff = abs((b_date - exp_dates[exp_idx]).days)
                if day_diff > date_tolerance_days:
                    continue
                e_cents = exp_cents_list[exp_idx]
                if e_cents < b_cents + fee_tolerance_cents:
                    raw_cands.append((day_diff, exp_idx, e_cents))

            if len(raw_cands) < 2:
                continue

            # 组合爆炸保护：候选集超 25 条时优先保留日期最接近的 25 条
            if len(raw_cands) > _MAX_SUBSET_CANDIDATES:
                raw_cands.sort(key=lambda t: (t[0], -t[2], t[1]))
                raw_cands = raw_cands[:_MAX_SUBSET_CANDIDATES]

            # 按金额降序传入剪枝 DFS
            dfs_cands = sorted(((t[1], t[2]) for t in raw_cands), key=lambda pair: (-pair[1], pair[0]))

            # 优先精确子集和；无精确解且允许手续费尾差时再放宽容差
            chosen_exps = _find_subset_match(dfs_cands, b_cents, max_bundle_size, tolerance_cents=0)
            if chosen_exps is None and fee_tolerance_cents > 0:
                chosen_exps = _find_subset_match(
                    dfs_cands, b_cents, max_bundle_size, tolerance_cents=fee_tolerance_cents
                )

            if chosen_exps is None or len(chosen_exps) < 2:
                continue

            # 立即 1 对 N 消费（绝不重复核销）
            matched_bank_indices.add(bank_idx)
            for exp_idx in chosen_exps:
                matched_exp_indices.add(exp_idx)

            consolidated_group_count += 1
            ordered_chosen = sorted(chosen_exps, key=lambda i: int(expenses[i].get("row_number", i)))
            n_bundle = len(ordered_chosen)
            sum_book = sum(exp_cents_list[i] for i in ordered_chosen)
            total_fee_diff = sum_book - b_cents
            if total_fee_diff != 0:
                fee_adjusted_count += 1

            # 财务分摊：前 N-1 条按账面额分摊银行实付，最后 1 条承接剩余尾差，确保 SUM(bank) == B.amount_cents
            allocated_bank = 0
            for pos, exp_idx in enumerate(ordered_chosen):
                e_cents = exp_cents_list[exp_idx]
                if pos < n_bundle - 1:
                    share_bank = e_cents
                    allocated_bank += share_bank
                else:
                    share_bank = b_cents - allocated_bank

                fee_suffix = (
                    f"，含小额手续费尾差 {abs(_cents_to_yuan(total_fee_diff)):.2f} 元"
                    if total_fee_diff != 0 and pos == n_bundle - 1
                    else ""
                )
                note = f"N对1合并付款核销 ({pos + 1}/{n_bundle}，银行总付 ¥{_cents_to_yuan(b_cents):.2f}{fee_suffix})"
                items.append(_make_pair_item("MATCHED", exp_idx, bank_idx, e_cents, share_bank, note))

    # ------------------------------------------------------------------
    # 第 4.5 轮：1 对 N 银行分批付款受限子集和核销（仅当 enable_split_payment_matching=True 时执行）
    # ------------------------------------------------------------------
    if enable_split_payment_matching:
        bank_by_party_split: dict[str, list[int]] = defaultdict(list)
        for bank_idx in range(len(bank_txs)):
            if bank_idx not in matched_bank_indices:
                bank_by_party_split[bank_parties[bank_idx]].append(bank_idx)

        rem_exps_split = [i for i in range(len(expenses)) if i not in matched_exp_indices]
        rem_exps_split.sort(
            key=lambda i: (str(expenses[i].get("expense_date") or ""), int(expenses[i].get("row_number", i)))
        )

        for exp_idx in rem_exps_split:
            if exp_idx in matched_exp_indices:
                continue
            party = exp_parties[exp_idx]
            party_banks = bank_by_party_split.get(party)
            if not party_banks:
                continue

            e_cents = exp_cents_list[exp_idx]
            e_date = exp_dates[exp_idx]
            max_single_bank = e_cents + (
                int(_to_cents(_cents_to_yuan(e_cents) * Decimal("0.13"))) + 2
                if enable_tax_rate_matching
                else fee_tolerance_cents
            )

            raw_bcands: list[tuple[int, int, int]] = []  # (day_diff, bank_idx, bank_cents)
            for bank_idx in party_banks:
                if bank_idx in matched_bank_indices:
                    continue
                day_diff = abs((bank_dates[bank_idx] - e_date).days)
                if day_diff > date_tolerance_days:
                    continue
                b_c = bank_cents_list[bank_idx]
                if b_c < max_single_bank:
                    raw_bcands.append((day_diff, bank_idx, b_c))

            if len(raw_bcands) < 2:
                continue

            if len(raw_bcands) > _MAX_SUBSET_CANDIDATES:
                raw_bcands.sort(key=lambda t: (t[0], -t[2], t[1]))
                raw_bcands = raw_bcands[:_MAX_SUBSET_CANDIDATES]

            dfs_bcands = sorted(((t[1], t[2]) for t in raw_bcands), key=lambda pair: (-pair[1], pair[0]))

            matched_kind = "exact"
            vat_pct_int = 0
            chosen_banks = _find_subset_match(dfs_bcands, e_cents, max_bundle_size, tolerance_cents=0)

            if chosen_banks is None and enable_tax_rate_matching:
                e_yuan = _cents_to_yuan(e_cents)
                for rate in tax_rates:
                    vat_target = _to_cents(e_yuan * (Decimal("1") + rate))
                    hit = _find_subset_match(
                        dfs_bcands, vat_target, max_bundle_size, tolerance_cents=_VAT_ROUNDING_TOLERANCE_CENTS
                    )
                    if hit is not None and len(hit) >= 2:
                        chosen_banks = hit
                        matched_kind = "vat"
                        vat_pct_int = int((rate * Decimal("100")).quantize(Decimal("1")))
                        break

            if chosen_banks is None and fee_tolerance_cents > 0:
                hit = _find_subset_match(dfs_bcands, e_cents, max_bundle_size, tolerance_cents=fee_tolerance_cents)
                if hit is not None and len(hit) >= 2:
                    chosen_banks = hit
                    matched_kind = "fee"

            if chosen_banks is None or len(chosen_banks) < 2:
                continue

            matched_exp_indices.add(exp_idx)
            for b_idx in chosen_banks:
                matched_bank_indices.add(b_idx)

            split_payment_group_count += 1
            ordered_banks = sorted(chosen_banks, key=lambda i: int(bank_txs[i].get("row_number", i)))
            n_parts = len(ordered_banks)
            sum_bank = sum(bank_cents_list[i] for i in ordered_banks)
            total_diff = e_cents - sum_bank
            if matched_kind == "vat":
                tax_adjusted_count += 1
            elif matched_kind == "fee" and total_diff != 0:
                fee_adjusted_count += 1

            # 严格财务分摊：前 N-1 笔按银行实付分摊账面额，最后 1 笔承接剩余尾差，确保 SUM(book) == e_cents
            allocated_book = 0
            for pos, b_idx in enumerate(ordered_banks):
                b_c = bank_cents_list[b_idx]
                if pos < n_parts - 1:
                    share_book = min(b_c, max(0, e_cents - allocated_book))
                    allocated_book += share_book
                else:
                    share_book = e_cents - allocated_book

                suffix = ""
                if pos == n_parts - 1:
                    if matched_kind == "vat":
                        suffix = f"，含增值税 {vat_pct_int}% 进项税额 {abs(_cents_to_yuan(total_diff)):.2f} 元"
                    elif total_diff != 0:
                        suffix = f"，含小额手续费尾差 {abs(_cents_to_yuan(total_diff)):.2f} 元"
                note = f"1对N分批付款核销 ({pos + 1}/{n_parts}，账面总额 ¥{_cents_to_yuan(e_cents):.2f}{suffix})"
                items.append(_make_pair_item("MATCHED", exp_idx, b_idx, share_book, b_c, note))

    # ------------------------------------------------------------------
    # 收尾差异归类（BOOK_ONLY / BANK_ONLY）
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
    # 财务勾稽恒等式自检与汇总统计（兼容含手续费尾差与 N 对 1 分摊）
    # ------------------------------------------------------------------
    book_total_cents = sum(exp_cents_list)
    bank_total_cents = sum(bank_cents_list)

    matched_items = [it for it in items if it["match_status"] == "MATCHED"]
    mismatch_items = [it for it in items if it["match_status"] == "AMOUNT_MISMATCH"]
    book_only_items = [it for it in items if it["match_status"] == "BOOK_ONLY"]
    bank_only_items = [it for it in items if it["match_status"] == "BANK_ONLY"]

    matched_amount_cents = sum(it["book_amount_cents"] for it in matched_items)
    matched_bank_amount_cents = sum(it["bank_amount_cents"] for it in matched_items)
    mismatch_book_cents = sum(it["book_amount_cents"] for it in mismatch_items)
    mismatch_bank_cents = sum(it["bank_amount_cents"] for it in mismatch_items)
    book_only_amount_cents = sum(it["book_amount_cents"] for it in book_only_items)
    bank_only_amount_cents = sum(it["bank_amount_cents"] for it in bank_only_items)
    net_diff_cents = book_total_cents - bank_total_cents

    book_balanced = (
        matched_amount_cents + mismatch_book_cents + book_only_amount_cents == book_total_cents
        and sum(it["book_amount_cents"] for it in items) == book_total_cents
    )
    bank_balanced = (
        matched_bank_amount_cents + mismatch_bank_cents + bank_only_amount_cents == bank_total_cents
        and sum(it["bank_amount_cents"] for it in items) == bank_total_cents
    )
    diff_balanced = sum(it["diff_cents"] for it in items) == net_diff_cents
    is_balanced = bool(book_balanced and bank_balanced and diff_balanced)
    assert is_balanced, "银企对账财务勾稽恒等式校验失败"

    if len(expenses) > 0:
        matched_book_count = max(0, len(expenses) - len(mismatch_items) - len(book_only_items))
        match_rate = round(matched_book_count / len(expenses) * 100.0, 2)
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
        "consolidated_group_count": consolidated_group_count,
        "split_payment_group_count": split_payment_group_count,
        "fee_adjusted_count": fee_adjusted_count,
        "tax_adjusted_count": tax_adjusted_count,
    }

    return {"summary": summary, "items": items}
