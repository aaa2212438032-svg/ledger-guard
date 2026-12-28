"""确定性反舞弊审计规则、往来单位实体归一化、稳健统计与企业策略配置测试套件。"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v20_baseline, evaluate_v32_precision
from src.api import app, get_db_path
from src.cleaner import clean_rows
from src.normalizer import are_vendors_similar, cluster_similar_vendors, normalize_vendor_name
from src.rules import (
    compute_voucher_risk_scores,
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_keyword_red_flags,
    detect_near_threshold_approvals,
    detect_split_approvals,
    detect_timing_anomalies,
)

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _rec(
    row_number: int,
    voucher_id: str,
    expense_date: str,
    department: str = "市场部",
    category: str = "办公用品",
    vendor: str = "齐心办公",
    amount: str = "100.00",
    note: str = "正常采购",
) -> dict:
    return {
        "row_number": row_number,
        "voucher_id": voucher_id,
        "expense_date": expense_date,
        "department": department,
        "category": category,
        "vendor": vendor,
        "amount": Decimal(amount),
        "note": note,
    }


def _xlsx_bytes(headers: list[str], rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_exact_duplicate_detected() -> None:
    """同日期、同供应商、同金额的两笔记录能被精准抓出重复。"""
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
    """仅日期或金额不同的两笔记录不会被误判为重复。"""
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
                "expense_date": "2026-03-02",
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
                "amount": "100.01",
                "note": "合同寄送",
            },
        ),
    ]

    clean_records, dirty_records = clean_rows(raw_rows)
    assert len(dirty_records) == 0
    assert detect_duplicate_claims(clean_records) == []


def test_split_approval_detected_for_2600_plus_2700() -> None:
    """同日同部门同供应商 2600 + 2700 = 5300 >= 5000 命中拆单。"""
    records = [
        _rec(2, "V001", "2026-02-01", "市场部", "办公用品", "齐心办公", "2600.00"),
        _rec(5, "V002", "2026-02-01", "市场部", "办公用品", "齐心办公", "2700.00"),
    ]
    alerts = detect_split_approvals(records)
    assert len(alerts) == 1
    assert alerts[0]["count"] == 2
    assert alerts[0]["total_amount"] == Decimal("5300.00")
    assert alerts[0]["threshold"] == Decimal("5000")
    assert alerts[0]["voucher_ids"] == ["V001", "V002"]
    assert alerts[0]["row_numbers"] == [2, 5]


def test_single_amount_ge_threshold_not_counted_as_split() -> None:
    """单笔金额 >= 5000 不算拆单，不参与拆单分组。"""
    records = [
        _rec(2, "V010", "2026-02-01", "市场部", "办公用品", "齐心办公", "5000.00"),
        _rec(3, "V011", "2026-02-01", "市场部", "办公用品", "齐心办公", "1200.00"),
        _rec(4, "V012", "2026-02-01", "市场部", "办公用品", "齐心办公", "6800.00"),
    ]
    assert detect_split_approvals(records) == []


def test_split_total_4999_99_not_flagged() -> None:
    """同组多笔合计 4999.99（严格低于 5000）不报警，且无浮点误差。"""
    records = [
        _rec(2, "V020", "2026-02-05", "研发部", "云与软件服务", "腾讯云服务", "2000.00"),
        _rec(3, "V021", "2026-02-05", "研发部", "云与软件服务", "腾讯云服务", "2999.99"),
    ]
    assert detect_split_approvals(records) == []


def test_outlier_detected_and_normal_values_not_flagged() -> None:
    """类别内大额尖峰命中，且正常值不误报。"""
    records = [
        _rec(2, "V101", "2026-01-01", "行政部", "办公用品", "得力办公", "100.00"),
        _rec(3, "V102", "2026-01-02", "行政部", "办公用品", "得力办公", "120.00"),
        _rec(4, "V103", "2026-01-03", "行政部", "办公用品", "得力办公", "130.00"),
        _rec(5, "V104", "2026-01-04", "行政部", "办公用品", "得力办公", "150.00"),
        _rec(6, "V105", "2026-01-05", "行政部", "办公用品", "得力办公", "140.00"),
        _rec(7, "V106", "2026-01-06", "行政部", "办公用品", "得力办公", "5000.00"),
    ]
    alerts = detect_amount_outliers(records)
    assert len(alerts) == 1
    assert alerts[0]["voucher_id"] == "V106"
    assert alerts[0]["row_number"] == 7
    assert alerts[0]["amount"] == Decimal("5000.00")
    assert alerts[0]["amount"] > alerts[0]["upper_bound"]


def test_outlier_categories_do_not_interfere() -> None:
    """不同费用类别之间互不干扰。"""
    records = [
        _rec(2, "V201", "2026-01-01", "销售部", "市内交通", "滴滴出行", "30.00"),
        _rec(3, "V202", "2026-01-02", "销售部", "市内交通", "滴滴出行", "40.00"),
        _rec(4, "V203", "2026-01-03", "销售部", "市内交通", "滴滴出行", "50.00"),
        _rec(5, "V204", "2026-01-04", "销售部", "市内交通", "滴滴出行", "60.00"),
        _rec(6, "V205", "2026-01-05", "销售部", "市内交通", "滴滴出行", "1000.00"),
        _rec(7, "V206", "2026-01-01", "销售部", "差旅住宿", "携程商旅", "1000.00"),
        _rec(8, "V207", "2026-01-02", "销售部", "差旅住宿", "携程商旅", "1100.00"),
        _rec(9, "V208", "2026-01-03", "销售部", "差旅住宿", "携程商旅", "1200.00"),
        _rec(10, "V209", "2026-01-04", "销售部", "差旅住宿", "携程商旅", "1300.00"),
    ]
    alerts = detect_amount_outliers(records)
    assert len(alerts) == 1
    assert alerts[0]["category"] == "市内交通"
    assert alerts[0]["voucher_id"] == "V205"


def test_outlier_small_group_skipped_and_zero_iqr_handled() -> None:
    """小样本（<4）跳过不报错；IQR == 0 时正常值不误报且尖峰能抓出。"""
    records = [
        _rec(2, "V301", "2026-01-01", "运营部", "小众类别", "供应商A", "10.00"),
        _rec(3, "V302", "2026-01-02", "运营部", "小众类别", "供应商A", "10.00"),
        _rec(4, "V303", "2026-01-03", "运营部", "小众类别", "供应商A", "99999.00"),
        _rec(5, "V304", "2026-01-01", "财务部", "快递物流", "顺丰速运", "100.00"),
        _rec(6, "V305", "2026-01-02", "财务部", "快递物流", "顺丰速运", "100.00"),
        _rec(7, "V306", "2026-01-03", "财务部", "快递物流", "顺丰速运", "100.00"),
        _rec(8, "V307", "2026-01-04", "财务部", "快递物流", "顺丰速运", "100.00"),
        _rec(9, "V308", "2026-01-05", "财务部", "快递物流", "顺丰速运", "500.00"),
    ]
    alerts = detect_amount_outliers(records)
    assert len(alerts) == 1
    assert alerts[0]["category"] == "快递物流"
    assert alerts[0]["voucher_id"] == "V308"
    assert alerts[0]["iqr"] == Decimal("0")
    assert alerts[0]["upper_bound"] == Decimal("100.00")


def test_cross_day_split_detected_with_window_3_but_not_window_1() -> None:
    """第 1 天 2600 + 第 3 天 2700，window_days=3 命中，window_days=1 不命中。"""
    records = [
        _rec(2, "V001", "2026-03-10", amount="2600.00"),
        _rec(3, "V002", "2026-03-12", amount="2700.00"),
    ]
    assert detect_split_approvals(records, window_days=1) == []

    alerts = detect_split_approvals(records, window_days=3)
    assert len(alerts) == 1
    assert alerts[0]["count"] == 2
    assert alerts[0]["total_amount"] == Decimal("5300.00")
    assert alerts[0]["voucher_ids"] == ["V001", "V002"]
    assert alerts[0]["group"]["start_date"] == "2026-03-10"
    assert alerts[0]["group"]["end_date"] == "2026-03-12"


def test_cross_day_split_boundary_and_deduplication() -> None:
    """相隔 4 天在 window_days=3 下不命中；连续 3 笔满足条件不重复刷屏。"""
    far_records = [
        _rec(2, "V010", "2026-03-10", amount="2600.00"),
        _rec(3, "V011", "2026-03-14", amount="2700.00"),
    ]
    assert detect_split_approvals(far_records, window_days=3) == []

    consecutive_records = [
        _rec(2, "V020", "2026-03-10", amount="2600.00"),
        _rec(3, "V021", "2026-03-11", amount="2600.00"),
        _rec(4, "V022", "2026-03-12", amount="2600.00"),
    ]
    alerts = detect_split_approvals(consecutive_records, window_days=3)
    assert len(alerts) == 1
    assert alerts[0]["count"] == 3
    assert alerts[0]["total_amount"] == Decimal("7800.00")
    assert alerts[0]["voucher_ids"] == ["V020", "V021", "V022"]


def test_materiality_threshold_filters_low_amount_outlier_noise() -> None:
    """120 元统计异常在 materiality_threshold=0 时命中，设为 500 时被过滤。"""
    records = [
        _rec(2, "V101", "2026-01-05", category="市内交通", amount="10.00"),
        _rec(3, "V102", "2026-01-06", category="市内交通", amount="12.00"),
        _rec(4, "V103", "2026-01-07", category="市内交通", amount="15.00"),
        _rec(5, "V104", "2026-01-08", category="市内交通", amount="11.00"),
        _rec(6, "V105", "2026-01-09", category="市内交通", amount="120.00"),
    ]
    alerts_zero = detect_amount_outliers(records, materiality_threshold=Decimal("0"))
    assert len(alerts_zero) == 1
    assert alerts_zero[0]["voucher_id"] == "V105"
    assert detect_amount_outliers(records, materiality_threshold=Decimal("500")) == []


def test_timing_anomalies_weekend_and_month_end_boundaries() -> None:
    """非工作日与大小月/闰年月末突击大额准确命中，正常工作日不误报。"""
    records = [
        _rec(2, "V201", "2026-01-12", amount="3500.00"),
        _rec(3, "V202", "2026-01-17", amount="800.00"),
        _rec(4, "V203", "2026-02-26", amount="2500.00"),
        _rec(5, "V204", "2024-02-29", amount="3000.00"),
        _rec(6, "V205", "2026-01-18", amount="150.00"),
    ]
    alerts = detect_timing_anomalies(
        records,
        period_end_days=3,
        period_end_min_amount=Decimal("2000"),
        materiality_threshold=Decimal("500"),
    )
    assert [a["voucher_id"] for a in alerts] == ["V204", "V202", "V203"]
    assert any("非工作日" in r for r in alerts[1]["reasons"])
    assert any("月末最后 3 天" in r for r in alerts[2]["reasons"])


def test_keyword_red_flags_detection_and_no_false_positive() -> None:
    """摘要敏感词命中并回传具体触发词，正常摘要不误报。"""
    records = [
        _rec(2, "V301", "2026-01-10", note="日常办公用品采购"),
        _rec(3, "V302", "2026-01-11", note="无票补登-历史业务垫付"),
        _rec(4, "V303", "2026-01-12", note="口头批准调账-临时客户礼品"),
    ]
    alerts = detect_keyword_red_flags(records)
    assert len(alerts) == 2
    assert alerts[0]["voucher_id"] == "V302"
    assert alerts[0]["matched_keywords"] == ["无票"]
    assert alerts[1]["voucher_id"] == "V303"
    assert set(alerts[1]["matched_keywords"]) == {"口头批准", "调账", "礼品"}


def test_vendor_normalization_similarity_and_negative_controls() -> None:
    """通用归一化与相似度测试（含全半角空格、括号地域、有限公司后缀及无关公司反例）。"""
    assert normalize_vendor_name("星河旅行网（上海）有限公司") == "星河"
    assert normalize_vendor_name("星河商旅") == "星河"
    assert are_vendors_similar("星河商旅", "星河旅行网（上海）有限公司") is True
    assert are_vendors_similar("绿洲餐饮", "绿洲\u3000餐饮") is True
    assert are_vendors_similar("北极云计算", "北极云计算有限公司北京分公司") is True

    assert are_vendors_similar("北极云计算", "南极云服务") is False
    assert are_vendors_similar("星河商旅", "绿洲餐饮") is False

    clusters = cluster_similar_vendors(
        ["星河商旅", "星河旅行网（上海）有限公司", "绿洲餐饮", "绿洲\u3000餐饮"]
    )
    assert clusters["星河商旅"] == clusters["星河旅行网（上海）有限公司"]
    assert clusters["绿洲餐饮"] == clusters["绿洲\u3000餐饮"]
    assert clusters["星河商旅"] != clusters["绿洲餐饮"]


def test_fuzzy_vendor_duplicate_with_date_tolerance_and_backward_compat() -> None:
    """实体变体 + 隔 1 天重复报销开启模糊匹配后准确命中，关闭时保持兼容不命中。"""
    records = [
        _rec(2, "V1", "2026-01-10", "销售部", "差旅住宿", "星河商旅", "1280.00"),
        _rec(3, "V2", "2026-01-11", "销售部", "差旅住宿", "星河旅行网（上海）有限公司", "1280.00"),
    ]
    assert detect_duplicate_claims(records) == []

    alerts = detect_duplicate_claims(records, enable_fuzzy_vendor=True, date_tolerance_days=1)
    assert len(alerts) == 1
    assert alerts[0]["voucher_ids"] == ["V1", "V2"]
    assert alerts[0]["match_mode"] == "实体归一化模糊匹配"


def test_fuzzy_vendor_cross_day_split_detection() -> None:
    """实体变体跨日拆单在开启模糊聚类后准确归组命中。"""
    records = [
        _rec(2, "S1", "2026-02-01", "研发部", "云与软件服务", "北极云计算", "2650.00"),
        _rec(3, "S2", "2026-02-03", "研发部", "云与软件服务", "北极云计算有限公司北京分公司", "2550.00"),
    ]
    assert detect_split_approvals(records, window_days=3, enable_fuzzy_vendor=False) == []

    alerts = detect_split_approvals(records, window_days=3, enable_fuzzy_vendor=True)
    assert len(alerts) == 1
    assert alerts[0]["voucher_ids"] == ["S1", "S2"]
    assert alerts[0]["total_amount"] == Decimal("5200.00")


def test_log_iqr_reduces_skewed_false_positives_and_small_sample_protection() -> None:
    """log_iqr 压低右偏正常大额误报且仍抓极端尖峰；min_group_size=10 保护小样本类别。"""
    skewed_amounts = [
        "120.00", "150.00", "180.00", "210.00", "260.00",
        "320.00", "410.00", "550.00", "720.00", "980.00",
        "2200.00",
        "25000.00",
    ]
    records = [
        _rec(i + 2, f"K{i}", "2026-01-10", "行政部", "办公用品", "文具商", amt)
        for i, amt in enumerate(skewed_amounts)
    ]
    iqr_hits = {a["voucher_id"] for a in detect_amount_outliers(records, method="iqr")}
    log_hits = {a["voucher_id"] for a in detect_amount_outliers(records, method="log_iqr")}

    assert "K11" in iqr_hits and "K11" in log_hits
    assert "K10" in iqr_hits
    assert "K10" not in log_hits

    small_recs = [
        _rec(i + 2, f"SM{i}", "2026-01-15", "财务部", "冷门咨询", "律所", amt)
        for i, amt in enumerate(["800.00", "820.00", "850.00", "870.00", "1680.00"])
    ]
    assert detect_amount_outliers(small_recs, min_group_size=10, method="log_iqr") == []


def test_multi_signal_voucher_risk_scores() -> None:
    """同时命中多条规则的凭证综合风险评分严格高于孤立单条告警。"""
    alerts = [
        {"rule_name": "duplicate_claims", "details": {"voucher_ids": ["V-MULTI", "V-SINGLE"]}},
        {"rule_name": "keyword_red_flags", "details": {"voucher_id": "V-MULTI"}},
        {"rule_name": "timing_anomalies", "details": {"voucher_id": "V-LOW"}},
    ]
    scored = compute_voucher_risk_scores(alerts)
    by_vid = {item["voucher_id"]: item for item in scored}

    assert scored[0]["voucher_id"] == "V-MULTI"
    assert by_vid["V-MULTI"]["risk_score"] == 100
    assert by_vid["V-MULTI"]["risk_level"] == "CRITICAL"
    assert by_vid["V-MULTI"]["risk_score"] > by_vid["V-SINGLE"]["risk_score"] > by_vid["V-LOW"]["risk_score"]


def test_precision_rules_benchmark_significantly_outperforms_v20_baseline() -> None:
    """评测提分回归断言（seed=42）：高精度规则组单表总体 F1/Precision/Recall 显著优于 v2.0。"""
    v20 = evaluate_v20_baseline(seed=42)
    v32 = evaluate_v32_precision(seed=42)

    assert v32["overall_audit_metrics"]["f1"] > v20["overall_audit_metrics"]["f1"] + 0.15
    assert v32["overall_audit_metrics"]["precision"] > v20["overall_audit_metrics"]["precision"] + 0.15
    assert v32["overall_audit_metrics"]["recall"] > v20["overall_audit_metrics"]["recall"] + 0.15
    assert v32["rule_metrics"]["duplicate_claims"]["recall"] > v20["rule_metrics"]["duplicate_claims"]["recall"] + 0.40
    assert v32["rule_metrics"]["amount_outliers"]["fp"] < v20["rule_metrics"]["amount_outliers"]["fp"] - 10


def test_configurable_split_threshold(tmp_path: Path) -> None:
    """可配置审批权限线 split_threshold=2000 检出 1200+1100，默认 5000 不触发。"""
    db_path = tmp_path / "split_thresh.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_bytes = _xlsx_bytes(
            ["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"],
            [
                ["S1", date(2026, 3, 5), "市场部", "团队餐饮", "西贝", 1200.00, "拆单1"],
                ["S2", date(2026, 3, 5), "市场部", "团队餐饮", "西贝", 1100.00, "拆单2"],
            ],
        )

        r_default = client.post(
            "/api/v1/audit/upload",
            files={"file": ("sp1.xlsx", exp_bytes, _XLSX_MIME)},
        )
        assert r_default.status_code == 200
        assert r_default.json()["alert_count"] == 0

        r_custom = client.post(
            "/api/v1/audit/upload",
            files={"file": ("sp2.xlsx", exp_bytes, _XLSX_MIME)},
            params={"split_threshold": "2000"},
        )
        assert r_custom.status_code == 200
        assert r_custom.json()["alert_count"] == 1
        assert r_custom.json()["alerts"][0]["rule_name"] == "split_approvals"
    finally:
        app.dependency_overrides.clear()


def test_exempt_travel_weekend_keeps_office_and_month_end() -> None:
    """差旅类非工作日豁免不影响周末办公用品与月末大额检查。"""
    records = [
        _rec(2, "T1", "2026-03-07", "销售部", "差旅住宿", "携程商旅", "800.00"),
        _rec(3, "T2", "2026-03-07", "行政部", "办公用品", "得力办公", "800.00"),
        _rec(4, "T3", "2026-03-31", "销售部", "差旅住宿", "携程商旅", "3500.00"),
    ]
    alerts = detect_timing_anomalies(records, exempt_travel_weekend=True)
    hit_ids = [a["voucher_id"] for a in alerts]
    assert "T1" not in hit_ids
    assert "T2" in hit_ids
    assert "T3" in hit_ids


def test_near_threshold_frequency_guard_and_category_override() -> None:
    """卡线区间单笔不触发，同组 >=2 笔中风险、>=3 笔高风险，支持分科目阈值覆盖。"""
    records = [
        _rec(2, "NT01", "2026-03-01", "行政部", "办公用品", "得力办公", "1950.00", "正常采买"),
        _rec(3, "NT02", "2026-03-02", "研发部", "办公用品", "晨光文具", "1850.00", "采买1"),
        _rec(4, "NT03", "2026-03-05", "研发部", "办公用品", "晨光文具", "1980.00", "采买2"),
        _rec(5, "NT04", "2026-03-02", "市场部", "业务招待", "金鼎酒楼", "4600.00", "招待1"),
        _rec(6, "NT05", "2026-03-06", "市场部", "业务招待", "金鼎酒楼", "4880.00", "招待2"),
        _rec(7, "NT06", "2026-03-10", "市场部", "业务招待", "金鼎酒楼", "4990.00", "招待3"),
    ]
    alerts = detect_near_threshold_approvals(
        records,
        default_threshold=Decimal("5000"),
        category_thresholds={"办公用品": Decimal("2000")},
        min_count=2,
    )
    assert len(alerts) == 2

    by_dept = {a["department"]: a for a in alerts}
    assert "行政部" not in by_dept
    assert by_dept["研发部"]["risk_level"] == "中风险"
    assert by_dept["研发部"]["threshold"] == Decimal("2000")
    assert by_dept["研发部"]["voucher_ids"] == ["NT02", "NT03"]
    assert by_dept["市场部"]["risk_level"] == "高风险"
    assert by_dept["市场部"]["threshold"] == Decimal("5000")
    assert by_dept["市场部"]["voucher_ids"] == ["NT04", "NT05", "NT06"]


def test_rules_crud_whitelist_custom_keywords_and_rerun(tmp_path: Path) -> None:
    """白名单保留在明细账与总体金额中且豁免疑点；自定义敏感词命中并支持原地重算。"""
    db_path = tmp_path / "rules_policy.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        r_cat = client.put(
            "/api/v1/rules/category-thresholds",
            json={"category": "办公用品", "threshold": "2000"},
        )
        assert r_cat.status_code == 200
        assert r_cat.json()["threshold_cents"] == 200000

        r_wl = client.post(
            "/api/v1/rules/whitelist",
            json={"vendor_name": "国网电力物业有限公司", "reason": "月度水电固定缴费", "added_by": "王审计"},
        )
        assert r_wl.status_code == 200

        r_kw = client.post(
            "/api/v1/rules/keywords",
            json={"keyword": "返点协调", "risk_level": "高风险", "note": "销售返点排查"},
        )
        assert r_kw.status_code == 200

        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "W001,2026-03-02,行政部,物业水电,国网电力物业有限公司,3000.00,电费1",
                "W002,2026-03-02,行政部,物业水电,国网电力物业有限公司,3000.00,电费2",
                "K001,2026-03-03,销售部,市场推广,星河会展,1500.00,渠道返点协调费用",
                "S001,2026-03-04,研发部,办公用品,得力办公,1200.00,耗材1",
                "S002,2026-03-04,研发部,办公用品,得力办公,1100.00,耗材2",
            ]
        ).encode("utf-8")

        up = client.post(
            "/api/v1/audit/upload?enable_keyword_rules=true&enable_near_threshold=true",
            files={"file": ("policy.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200, up.text
        up_data = up.json()
        batch_id = up_data["batch_id"]
        assert up_data["whitelist_exempt_count"] == 2

        exp_resp = client.get(f"/api/v1/batches/{batch_id}/expenses")
        assert exp_resp.json()["expense_count"] == 5
        sum_resp = client.get(f"/api/v1/batches/{batch_id}/summary")
        assert sum_resp.json()["whitelist_exempt_count"] == 2
        assert sum(d["total_amount_cents"] for d in sum_resp.json()["departments"]) == 980000

        alerts = up_data["alerts"]
        all_flagged_vouchers = set()
        for a in alerts:
            d = a["details"]
            if d.get("voucher_id"):
                all_flagged_vouchers.add(d["voucher_id"])
            for v in d.get("voucher_ids") or []:
                all_flagged_vouchers.add(v)
        assert "W001" not in all_flagged_vouchers
        assert "W002" not in all_flagged_vouchers
        assert "K001" in all_flagged_vouchers
        assert "S001" in all_flagged_vouchers and "S002" in all_flagged_vouchers

        kw_alert = next(a for a in alerts if a["rule_name"] == "keyword_red_flags")
        assert "返点协调" in kw_alert["summary"]
        assert "自定义敏感词" in kw_alert["summary"]

        wl_id = r_wl.json()["id"]
        assert client.delete(f"/api/v1/rules/whitelist/{wl_id}").status_code == 200
        rerun = client.post(f"/api/v1/batches/{batch_id}/rerun-rules")
        assert rerun.status_code == 200, rerun.text
        assert rerun.json()["whitelist_exempt_count"] == 0
        assert any(a["rule_name"] == "duplicate_claims" for a in rerun.json()["alerts"])
    finally:
        app.dependency_overrides.clear()


def test_single_risk_score_definition_in_rules_module() -> None:
    """确认 src/rules.py 中 compute_voucher_risk_scores 与权重表仅定义 1 次。"""
    rules_src = (Path(__file__).resolve().parent.parent / "src" / "rules.py").read_text(encoding="utf-8")
    assert rules_src.count("def compute_voucher_risk_scores") == 1
    assert rules_src.count("_RULE_BASE_WEIGHTS:") == 1
