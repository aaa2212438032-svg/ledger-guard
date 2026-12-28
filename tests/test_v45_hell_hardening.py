"""v4.5 地狱级混沌压测缺陷清零与实务能力增强回归测试套件（全离线）。

覆盖全部 P0 / P1 / C10 修复：
1. P0-1：非法日历日期（2026-02-30）在 cleaner 阶段精准隔离，杜绝 /reconcile 500 崩溃；
2. P0-2：隐形零宽空格（\\u200b / \\ufeff / \\u00a0）自动剥离，零静默丢数；
3. P0-3：GB18030 TSV 含未闭合双引号（15"显示器 / XSS）容错解析不崩溃；
4. P1-1 / C10A：用友/金蝶未合并多行空凭证+空日期自动向下继承，且保留真脏行隔离；
5. P1-2 / P1-3：辅助核算-客商自动映射，本年累计优先于本月合计/过次页作为表内试算总额；
6. P1-5 / C10C：网银附言内嵌凭证号正则提取（防误伤纯日期）；
7. P1-6 / C10B：银行 1 对 N 分批付款核销（含双边平衡恒等式、match_rate <= 100% 及持久化）。
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import app, get_db_path
from src.cleaner import clean_rows
from src.reconciler import (
    _clean_bank_raw_rows,
    _extract_ref_voucher_from_memo,
    reconcile_ledger_and_bank,
)
from src.storage import init_db
from src.universal_ingest import (
    extract_mapped_rows_and_summaries,
    infer_column_mapping,
    normalize_amount_str,
    read_tabular_sheets,
)


def _make_client(tmp_path: Path) -> TestClient:
    db_path = tmp_path / "v45_test.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    return TestClient(app)


def test_p0_invalid_calendar_date_quarantined_and_zero_width_space_cleaned() -> None:
    """2026-02-30 必须进 dirty_records；含零宽空格 \\u200b 的合法金额必须无损解析。"""
    assert normalize_amount_str(" 1,280.50\u200b ") == "1280.50"
    assert normalize_amount_str("\ufeff¥3,400.00\u00a0") == "3400.00"

    clean, dirty = clean_rows(
        [
            (
                2,
                {
                    "voucher_id": "V-OK",
                    "expense_date": "2026-03-10\u200b",
                    "department": "销售部",
                    "category": "差旅住宿",
                    "vendor": "华住酒店",
                    "amount": "1280.50\u200b",
                    "note": "正常出差",
                },
            ),
            (
                3,
                {
                    "voucher_id": "V-BAD-DATE",
                    "expense_date": "2026-02-30",
                    "department": "销售部",
                    "category": "差旅住宿",
                    "vendor": "华住酒店",
                    "amount": "500.00",
                    "note": "非法闰月日期",
                },
            ),
        ]
    )
    assert len(clean) == 1
    assert clean[0]["voucher_id"] == "V-OK"
    assert clean[0]["expense_date"] == "2026-03-10"
    assert clean[0]["amount"] == Decimal("1280.50")

    assert len(dirty) == 1
    assert dirty[0]["voucher_id"] == "V-BAD-DATE"
    assert any("日期格式非法" in r for r in dirty[0]["reasons"])


def test_p0_tsv_with_unclosed_double_quotes_parses_cleanly() -> None:
    """含孤立未闭合双引号的 GB18030 TSV 网银流水绝不得触发 field larger than field limit 崩溃。"""
    tsv = (
        "交易流水号\t付款日期\t对方户名\t实付金额\t附言凭证号\t用途\n"
        '20260101000000000001\t2026-03-05\t"><img src=x>商贸\t1200.00\tV-1\t采购15"显示器\n'
        "20260101000000000002\t2026-03-06\t晨光文具\t350.00\tV-2\t办公耗材\n"
    )
    parsed = read_tabular_sheets(tsv.encode("gb18030"), filename="cmb_unclosed_quote.tsv")
    assert parsed["detected_format"] == "tsv"
    rows = parsed["sheets"][0]["rows"]
    assert len(rows) == 3
    assert rows[1][0] == "20260101000000000001"
    assert rows[2][2] == "晨光文具"


def test_p1_vendor_alias_summary_priority_and_unmerged_forward_fill() -> None:
    """验证 辅助核算-客商 自动映射、本年累计优先试算、及未合并续行向下继承与真脏行区分。"""
    headers = [
        "凭证字号(含字)",
        "制单日期/记账日",
        "核算部门(末级)",
        "费用科目名称",
        "辅助核算-客商",
        "借方本币(RMB)",
        "贷方本币(RMB)",
        "摘要说明(ERP)",
    ]
    rows = [
        headers,
        ["记-202601-0001", "2026-01-05", "研发部", "办公用品", "京东企业购", "600.00", "", "多行凭证首行"],
        ["", "", "研发部", "办公用品", "京东企业购", "400.00", "", "未合并续行（应向下继承）"],
        ["", "2026-01-08", "财务部", "办公用品", "齐心办公", "200.00", "", "仅缺凭证号的真脏行"],
        ["过次页", "", "", "", "", "1,200.00", "", "过次页"],
        ["", "", "本月合计", "", "", "1,200.00", "", "1月小计"],
        ["记-202602-0002", "2026-02-05", "销售部", "差旅住宿", "华住酒店", "1,000.00", "", "2月差旅"],
        ["", "", "本月合计", "", "", "1,000.00", "", "2月小计"],
        ["", "", "本年累计", "", "", "2,200.00", "", "全年合计"],
    ]

    sug = infer_column_mapping(headers, rows[1:4], file_kind="expense")
    assert sug["vendor"]["source_col"] == "辅助核算-客商"

    col_map = {k: v["source_col"] for k, v in sug.items() if v["source_col"]}
    ext = extract_mapped_rows_and_summaries(rows, 0, col_map, file_kind="expense")

    # 1. 表内试算必须优先选中 本年累计=2200.00，而非最后一个 本月合计=1000.00
    tr = ext["table_reconciliation"]
    assert tr["source_total"] == "2200.00"
    assert tr["parsed_total"] == "2200.00"
    assert tr["diff_amount"] == "0.00"

    # 2. 第 2 条未合并续行成功继承 记-202601-0001 与 2026-01-05；第 3 条真脏行保留空 voucher_id 交 cleaner 隔离
    recs = ext["raw_records"]
    assert recs[1][1]["voucher_id"] == "记-202601-0001"
    assert recs[1][1]["expense_date"] == "2026-01-05"
    assert recs[2][1]["voucher_id"] == ""

    clean, dirty = clean_rows(recs)
    assert len(clean) == 3
    assert len(dirty) == 1
    assert any("voucher_id" in r for r in dirty[0]["reasons"])


def test_c10c_memo_voucher_extraction_and_c10b_split_payment_reconciliation(tmp_path: Path) -> None:
    """验证网银附言凭证号提取（防误伤纯日期）与 1 对 N 分批付款核销 + 持久化 + match_rate <= 100%。"""
    # 1. 附言凭证号提取与防误伤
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

    # 2. 1 对 N 分批付款纯逻辑测试（向后兼容 + 开启核销）
    expenses = [
        {
            "id": 1,
            "row_number": 2,
            "voucher_id": "V-SPLIT-1",
            "expense_date": "2026-11-10",
            "department": "研发部",
            "vendor": "软通动力",
            "amount": Decimal("12000.00"),
            "amount_cents": 1200000,
        },
        {
            "id": 2,
            "row_number": 3,
            "voucher_id": "记-202611-00580",
            "expense_date": "2026-11-16",
            "department": "生产运营部",
            "vendor": "德邦物流",
            "amount": Decimal("1550.00"),
            "amount_cents": 155000,
        },
    ]
    bank_txs = [
        {
            "id": 10,
            "row_number": 2,
            "bank_tx_id": "BK-S1",
            "tx_date": "2026-11-10",
            "counterparty": "软通动力信息技术（集团）股份有限公司",
            "amount": Decimal("7000.00"),
            "amount_cents": 700000,
            "ref_voucher_id": "",
            "memo": "首笔分批款",
        },
        {
            "id": 11,
            "row_number": 3,
            "bank_tx_id": "BK-S2",
            "tx_date": "2026-11-11",
            "counterparty": "软通动力信息技术（集团）股份有限公司",
            "amount": Decimal("5000.00"),
            "amount_cents": 500000,
            "ref_voucher_id": "",
            "memo": "尾款分批款",
        },
        {
            "id": 12,
            "row_number": 4,
            "bank_tx_id": "BK-M1",
            "tx_date": "2026-11-17",
            "counterparty": "德邦物流股份有限公司",
            "amount": Decimal("1500.00"),
            "amount_cents": 150000,
            "ref_voucher_id": "",
            "memo": "代付运费 凭证号:记-202611-00580 扣减50",
        },
    ]

    # 默认关闭 1 对 N -> V-SPLIT-1 保持 BOOK_ONLY，但附言提取已把 记-202611-00580 精准识别为 AMOUNT_MISMATCH
    res_off = reconcile_ledger_and_bank(
        expenses, bank_txs, enable_fuzzy_counterparty=True, enable_split_payment_matching=False
    )
    assert res_off["summary"]["is_balanced"] is True
    assert res_off["summary"]["split_payment_group_count"] == 0
    assert res_off["summary"]["mismatch_count"] == 1
    assert res_off["summary"]["book_only_count"] == 1

    # 开启 1 对 N -> V-SPLIT-1 被 2 笔银行分批核销，is_balanced == True 且 match_rate == 50.0 (1/2，非 100%)
    res_on = reconcile_ledger_and_bank(
        expenses, bank_txs, enable_fuzzy_counterparty=True, enable_split_payment_matching=True
    )
    assert res_on["summary"]["is_balanced"] is True
    assert res_on["summary"]["split_payment_group_count"] == 1
    assert res_on["summary"]["mismatch_count"] == 1
    assert res_on["summary"]["book_only_count"] == 0
    assert res_on["summary"]["bank_only_count"] == 0
    assert res_on["summary"]["match_rate"] == 50.0

    # 3. 端到端 API 持久化验证（验证全匹配时 match_rate == 100.0，绝不超过 100%）
    client = _make_client(tmp_path)
    try:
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
        assert s["book_only_count"] == 0
        assert s["bank_only_count"] == 0

        fetched = client.get(f"/api/v1/batches/{bid}/reconciliation").json()["summary"]
        assert fetched["split_payment_group_count"] == 1
        assert fetched["match_rate"] == 100.0
        assert fetched["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()
