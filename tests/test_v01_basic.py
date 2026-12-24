"""LedgerGuard v0.1 自动化测试（使用内存数据，不依赖外部 CSV）。"""

from decimal import Decimal

from src.cleaner import clean_rows
from src.rules import detect_duplicate_claims


def test_dirty_records_missing_or_negative_amount() -> None:
    """场景 1：金额缺失或为负数时，能准确隔离到 dirty_records 并附带原因。"""
    raw_rows = [
        (
            2,
            {
                "voucher_id": "V001",
                "expense_date": "2026-01-10",
                "department": "行政部",
                "category": "办公用品",
                "vendor": "晨光文具",
                "amount": "",
                "note": "漏填金额",
            },
        ),
        (
            3,
            {
                "voucher_id": "V002",
                "expense_date": "2026-01-11",
                "department": "销售部",
                "category": "市内交通",
                "vendor": "滴滴出行",
                "amount": "-120.50",
                "note": "负数金额",
            },
        ),
    ]

    clean_records, dirty_records = clean_rows(raw_rows)

    assert len(clean_records) == 0
    assert len(dirty_records) == 2

    assert dirty_records[0]["row_number"] == 2
    assert dirty_records[0]["voucher_id"] == "V001"
    assert any("金额缺失" in r for r in dirty_records[0]["reasons"])

    assert dirty_records[1]["row_number"] == 3
    assert dirty_records[1]["voucher_id"] == "V002"
    assert any("小于等于0" in r for r in dirty_records[1]["reasons"])


def test_normal_unique_records_no_false_positive() -> None:
    """场景 2：正常且不重复的记录不会误报。"""
    raw_rows = [
        (
            2,
            {
                "voucher_id": "V001",
                "expense_date": "2026-01-10",
                "department": "研发部",
                "category": "云与软件服务",
                "vendor": "阿里云计算",
                "amount": "500.00",
                "note": "服务器续费",
            },
        ),
        (
            3,
            {
                "voucher_id": "V002",
                "expense_date": "2026-01-12",
                "department": "市场部",
                "category": "团队餐饮",
                "vendor": "海底捞餐饮",
                "amount": "680.50",
                "note": "部门聚餐",
            },
        ),
    ]

    clean_records, dirty_records = clean_rows(raw_rows)
    alerts = detect_duplicate_claims(clean_records)

    assert len(dirty_records) == 0
    assert len(clean_records) == 2
    assert alerts == []


def test_exact_duplicate_detected() -> None:
    """场景 3：同日期、同供应商、同金额的两笔记录能被精准抓出重复。"""
    raw_rows = [
        (
            5,
            {
                "voucher_id": "V010",
                "expense_date": "2026-02-01",
                "department": "销售部",
                "category": "差旅住宿",
                "vendor": "携程商旅",
                "amount": " 1280.00 ",
                "note": "出差住宿",
            },
        ),
        (
            9,
            {
                "voucher_id": "V011",
                "expense_date": "2026-02-01",
                "department": "销售部",
                "category": "差旅住宿",
                "vendor": " 携程商旅",
                "amount": "1280.00",
                "note": "重复报销",
            },
        ),
    ]

    clean_records, dirty_records = clean_rows(raw_rows)
    alerts = detect_duplicate_claims(clean_records)

    assert len(dirty_records) == 0
    assert len(alerts) == 1
    assert alerts[0]["count"] == 2
    assert alerts[0]["fingerprint"] == {
        "expense_date": "2026-02-01",
        "vendor": "携程商旅",
        "amount": Decimal("1280.00"),
    }
    assert alerts[0]["voucher_ids"] == ["V010", "V011"]
    assert alerts[0]["row_numbers"] == [5, 9]


def test_different_date_or_amount_not_flagged() -> None:
    """场景 4：仅日期或金额不同的两笔记录不会被误判为重复。"""
    raw_rows = [
        (
            2,
            {
                "voucher_id": "V020",
                "expense_date": "2026-03-01",
                "department": "运营部",
                "category": "快递物流",
                "vendor": "顺丰速运",
                "amount": "100.00",
                "note": "合同寄送",
            },
        ),
        (
            3,
            {
                "voucher_id": "V021",
                "expense_date": "2026-03-02",  # 仅日期不同
                "department": "运营部",
                "category": "快递物流",
                "vendor": "顺丰速运",
                "amount": "100.00",
                "note": "合同寄送",
            },
        ),
        (
            4,
            {
                "voucher_id": "V022",
                "expense_date": "2026-03-01",
                "department": "运营部",
                "category": "快递物流",
                "vendor": "顺丰速运",
                "amount": "100.01",  # 仅金额不同
                "note": "合同寄送",
            },
        ),
    ]

    clean_records, dirty_records = clean_rows(raw_rows)
    alerts = detect_duplicate_claims(clean_records)

    assert len(dirty_records) == 0
    assert alerts == []
