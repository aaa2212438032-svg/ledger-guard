"""LedgerGuard v0.1.2 自动化测试：疑似拆单检测与 IQR 大额异常尖峰检测。"""

from decimal import Decimal

from src.rules import detect_amount_outliers, detect_split_approvals


def _make_record(
    row_number: int,
    voucher_id: str,
    expense_date: str,
    department: str,
    category: str,
    vendor: str,
    amount: str,
) -> dict:
    return {
        "row_number": row_number,
        "voucher_id": voucher_id,
        "expense_date": expense_date,
        "department": department,
        "category": category,
        "vendor": vendor,
        "amount": Decimal(amount),
        "note": "",
    }


def test_split_approval_detected_for_2600_plus_2700() -> None:
    """场景 1：同日同部门同供应商 2600 + 2700 = 5300 >= 5000 命中拆单。"""
    records = [
        _make_record(2, "V001", "2026-02-01", "市场部", "办公用品", "齐心办公", "2600.00"),
        _make_record(5, "V002", "2026-02-01", "市场部", "办公用品", "齐心办公", "2700.00"),
    ]

    alerts = detect_split_approvals(records)

    assert len(alerts) == 1
    assert alerts[0]["count"] == 2
    assert alerts[0]["total_amount"] == Decimal("5300.00")
    assert alerts[0]["threshold"] == Decimal("5000")
    assert alerts[0]["voucher_ids"] == ["V001", "V002"]
    assert alerts[0]["row_numbers"] == [2, 5]


def test_single_amount_ge_threshold_not_counted_as_split() -> None:
    """场景 2：单笔金额 >= 5000 不算拆单，不参与拆单分组。"""
    records = [
        _make_record(2, "V010", "2026-02-01", "市场部", "办公用品", "齐心办公", "5000.00"),
        _make_record(3, "V011", "2026-02-01", "市场部", "办公用品", "齐心办公", "1200.00"),
        _make_record(4, "V012", "2026-02-01", "市场部", "办公用品", "齐心办公", "6800.00"),
    ]

    alerts = detect_split_approvals(records)

    assert alerts == []


def test_split_total_4999_99_not_flagged() -> None:
    """场景 3：同组多笔合计 4999.99（严格低于 5000）不报警，且无浮点误差。"""
    records = [
        _make_record(2, "V020", "2026-02-05", "研发部", "云与软件服务", "腾讯云服务", "2000.00"),
        _make_record(3, "V021", "2026-02-05", "研发部", "云与软件服务", "腾讯云服务", "2999.99"),
    ]

    alerts = detect_split_approvals(records)

    assert alerts == []


def test_outlier_detected_and_normal_values_not_flagged() -> None:
    """场景 4：类别内大额尖峰命中，且正常值不误报。"""
    records = [
        _make_record(2, "V101", "2026-01-01", "行政部", "办公用品", "得力办公", "100.00"),
        _make_record(3, "V102", "2026-01-02", "行政部", "办公用品", "得力办公", "120.00"),
        _make_record(4, "V103", "2026-01-03", "行政部", "办公用品", "得力办公", "130.00"),
        _make_record(5, "V104", "2026-01-04", "行政部", "办公用品", "得力办公", "150.00"),
        _make_record(6, "V105", "2026-01-05", "行政部", "办公用品", "得力办公", "140.00"),
        _make_record(7, "V106", "2026-01-06", "行政部", "办公用品", "得力办公", "5000.00"),
    ]

    alerts = detect_amount_outliers(records)

    assert len(alerts) == 1
    assert alerts[0]["voucher_id"] == "V106"
    assert alerts[0]["row_number"] == 7
    assert alerts[0]["amount"] == Decimal("5000.00")
    assert alerts[0]["amount"] > alerts[0]["upper_bound"]


def test_outlier_categories_do_not_interfere() -> None:
    """场景 5：不同费用类别之间互不干扰。"""
    records = [
        # 市内交通：正常区间 30~60，出现 1000 应算尖峰
        _make_record(2, "V201", "2026-01-01", "销售部", "市内交通", "滴滴出行", "30.00"),
        _make_record(3, "V202", "2026-01-02", "销售部", "市内交通", "滴滴出行", "40.00"),
        _make_record(4, "V203", "2026-01-03", "销售部", "市内交通", "滴滴出行", "50.00"),
        _make_record(5, "V204", "2026-01-04", "销售部", "市内交通", "滴滴出行", "60.00"),
        _make_record(6, "V205", "2026-01-05", "销售部", "市内交通", "滴滴出行", "1000.00"),
        # 差旅住宿：日常就是 1000~1300，不应受市内交通影响，也不应误报
        _make_record(7, "V206", "2026-01-01", "销售部", "差旅住宿", "携程商旅", "1000.00"),
        _make_record(8, "V207", "2026-01-02", "销售部", "差旅住宿", "携程商旅", "1100.00"),
        _make_record(9, "V208", "2026-01-03", "销售部", "差旅住宿", "携程商旅", "1200.00"),
        _make_record(10, "V209", "2026-01-04", "销售部", "差旅住宿", "携程商旅", "1300.00"),
    ]

    alerts = detect_amount_outliers(records)

    assert len(alerts) == 1
    assert alerts[0]["category"] == "市内交通"
    assert alerts[0]["voucher_id"] == "V205"


def test_outlier_small_group_skipped_and_zero_iqr_handled() -> None:
    """场景 6：小样本（<4）跳过不报错；IQR == 0 时正常值不误报且尖峰能抓出。"""
    records = [
        # 小样本：仅 3 条，即使有一笔极大值也跳过不报警
        _make_record(2, "V301", "2026-01-01", "运营部", "小众类别", "供应商A", "10.00"),
        _make_record(3, "V302", "2026-01-02", "运营部", "小众类别", "供应商A", "10.00"),
        _make_record(4, "V303", "2026-01-03", "运营部", "小众类别", "供应商A", "99999.00"),
        # 全员同金额（IQR == 0）：正常 100.00 不误报，尖峰 500.00 能抓出
        _make_record(5, "V304", "2026-01-01", "财务部", "快递物流", "顺丰速运", "100.00"),
        _make_record(6, "V305", "2026-01-02", "财务部", "快递物流", "顺丰速运", "100.00"),
        _make_record(7, "V306", "2026-01-03", "财务部", "快递物流", "顺丰速运", "100.00"),
        _make_record(8, "V307", "2026-01-04", "财务部", "快递物流", "顺丰速运", "100.00"),
        _make_record(9, "V308", "2026-01-05", "财务部", "快递物流", "顺丰速运", "500.00"),
    ]

    alerts = detect_amount_outliers(records)

    assert len(alerts) == 1
    assert alerts[0]["category"] == "快递物流"
    assert alerts[0]["voucher_id"] == "V308"
    assert alerts[0]["iqr"] == Decimal("0")
    assert alerts[0]["upper_bound"] == Decimal("100.00")
