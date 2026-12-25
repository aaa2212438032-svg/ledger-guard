"""v3.2 实体归一化、右偏稳健统计与多信号风险评分自动化测试（pytest）。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from benchmarks.evaluate import evaluate_v20_baseline, evaluate_v32_precision
from src.api import app, get_db_path
from src.normalizer import are_vendors_similar, cluster_similar_vendors, normalize_vendor_name
from src.rules import (
    compute_voucher_risk_scores,
    detect_amount_outliers,
    detect_duplicate_claims,
    detect_split_approvals,
)


def _rec(
    vid: str,
    dt: str,
    dept: str,
    cat: str,
    vendor: str,
    amt: str,
    row_num: int = 2,
    note: str = "测试",
) -> dict:
    return {
        "row_number": row_num,
        "voucher_id": vid,
        "expense_date": dt,
        "department": dept,
        "category": cat,
        "vendor": vendor,
        "amount": Decimal(amt),
        "note": note,
    }


def test_vendor_normalization_similarity_and_negative_controls() -> None:
    """场景 1：通用归一化与相似度测试（含全半角空格、括号地域、有限公司后缀及无关公司反例）。"""
    assert normalize_vendor_name("星河旅行网（上海）有限公司") == "星河"
    assert normalize_vendor_name("星河商旅") == "星河"
    assert are_vendors_similar("星河商旅", "星河旅行网（上海）有限公司") is True
    assert are_vendors_similar("绿洲餐饮", "绿洲　餐饮") is True
    assert are_vendors_similar("北极云计算", "北极云计算有限公司北京分公司") is True

    # 反例：两个无关企业绝不能误合并
    assert are_vendors_similar("北极云计算", "南极云服务") is False
    assert are_vendors_similar("星河商旅", "绿洲餐饮") is False

    clusters = cluster_similar_vendors(
        ["星河商旅", "星河旅行网（上海）有限公司", "绿洲餐饮", "绿洲　餐饮"]
    )
    assert clusters["星河商旅"] == clusters["星河旅行网（上海）有限公司"]
    assert clusters["绿洲餐饮"] == clusters["绿洲　餐饮"]
    assert clusters["星河商旅"] != clusters["绿洲餐饮"]


def test_fuzzy_vendor_duplicate_with_date_tolerance_and_backward_compat() -> None:
    """场景 2：实体变体 + 隔 1 天重复报销开启模糊匹配后准确命中，关闭时保持旧行为不命中。"""
    records = [
        _rec("V1", "2026-01-10", "销售部", "差旅住宿", "星河商旅", "1280.00", row_num=2),
        _rec("V2", "2026-01-11", "销售部", "差旅住宿", "星河旅行网（上海）有限公司", "1280.00", row_num=3),
    ]

    # 默认旧模式：不命中
    assert detect_duplicate_claims(records) == []

    # 开启 v3.2 实体归一化 + 1 天容差：精准命中
    alerts = detect_duplicate_claims(records, enable_fuzzy_vendor=True, date_tolerance_days=1)
    assert len(alerts) == 1
    assert alerts[0]["voucher_ids"] == ["V1", "V2"]
    assert alerts[0]["match_mode"] == "实体归一化模糊匹配"


def test_fuzzy_vendor_cross_day_split_detection() -> None:
    """场景 3：实体变体跨日拆单在开启模糊聚类后准确归组命中。"""
    records = [
        _rec("S1", "2026-02-01", "研发部", "云与软件服务", "北极云计算", "2650.00", row_num=2),
        _rec("S2", "2026-02-03", "研发部", "云与软件服务", "北极云计算有限公司北京分公司", "2550.00", row_num=3),
    ]

    assert detect_split_approvals(records, window_days=3, enable_fuzzy_vendor=False) == []
    alerts = detect_split_approvals(records, window_days=3, enable_fuzzy_vendor=True)
    assert len(alerts) == 1
    assert alerts[0]["voucher_ids"] == ["S1", "S2"]
    assert alerts[0]["total_amount"] == Decimal("5200.00")


def test_log_iqr_reduces_skewed_false_positives_and_small_sample_protection() -> None:
    """场景 4：log_iqr 压低右偏正常大额误报且仍抓极端尖峰；min_group_size=10 保护 5 笔小样本类别。"""
    # 右偏常规分布（10 笔常规 + 1 笔合法高尾 2200 + 1 笔极端假账 25000）
    skewed_amounts = [
        "120.00", "150.00", "180.00", "210.00", "260.00",
        "320.00", "410.00", "550.00", "720.00", "980.00",
        "2200.00",   # 合法右偏高尾
        "25000.00",  # 极端假账尖峰
    ]
    records = [
        _rec(f"K{i}", "2026-01-10", "行政部", "办公用品", "文具商", amt, row_num=i + 2)
        for i, amt in enumerate(skewed_amounts)
    ]
    iqr_hits = {a["voucher_id"] for a in detect_amount_outliers(records, method="iqr")}
    log_hits = {a["voucher_id"] for a in detect_amount_outliers(records, method="log_iqr")}

    assert "K11" in iqr_hits and "K11" in log_hits  # 25000 极端尖峰必须抓到
    assert "K10" in iqr_hits                        # 普通 IQR 误伤 2200
    assert "K10" not in log_hits                    # log_iqr 不误伤合法右偏高尾

    # 小样本冷门类别（5 笔）：min_group_size=10 时完全跳过不误报
    small_recs = [
        _rec(f"SM{i}", "2026-01-15", "财务部", "冷门咨询", "律所", amt, row_num=i + 2)
        for i, amt in enumerate(["800.00", "820.00", "850.00", "870.00", "1680.00"])
    ]
    assert detect_amount_outliers(small_recs, min_group_size=10, method="log_iqr") == []


def test_multi_signal_voucher_risk_scores() -> None:
    """场景 5：同时命中多条规则的凭证综合风险评分严格高于孤立单条告警。"""
    alerts = [
        {"rule_name": "duplicate_claims", "details": {"voucher_ids": ["V-MULTI", "V-SINGLE"]}},
        {"rule_name": "keyword_red_flags", "details": {"voucher_id": "V-MULTI"}},
        {"rule_name": "timing_anomalies", "details": {"voucher_id": "V-LOW"}},
    ]
    scored = compute_voucher_risk_scores(alerts)
    by_vid = {item["voucher_id"]: item for item in scored}

    assert scored[0]["voucher_id"] == "V-MULTI"
    assert by_vid["V-MULTI"]["risk_score"] == 100  # 45 + 40 + 15 = 100
    assert by_vid["V-MULTI"]["risk_level"] == "CRITICAL"
    assert by_vid["V-MULTI"]["risk_score"] > by_vid["V-SINGLE"]["risk_score"] > by_vid["V-LOW"]["risk_score"]


def test_fastapi_v32_params_200_and_invalid_method_400(tmp_path: Path) -> None:
    """场景 6：FastAPI 新参数 200 生效，非法 outlier_method 返回 400。"""
    db_path = tmp_path / "v32_api.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "VA1,2026-01-10,销售部,差旅住宿,星河商旅,1280.00,住宿",
                "VA2,2026-01-11,销售部,差旅住宿,星河旅行网（上海）有限公司,1280.00,住宿",
            ]
        ).encode("utf-8-sig")

        bad = client.post(
            "/api/v1/audit/upload",
            params={"outlier_method": "invalid_algo"},
            files={"file": ("t.csv", csv_bytes, "text/csv")},
        )
        assert bad.status_code == 400

        ok = client.post(
            "/api/v1/audit/upload",
            params={
                "enable_fuzzy_vendor": "true",
                "duplicate_date_tolerance": 1,
                "outlier_method": "log_iqr",
                "min_group_size": 10,
            },
            files={"file": ("t.csv", csv_bytes, "text/csv")},
        )
        assert ok.status_code == 200
        assert ok.json()["alert_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_v32_benchmark_significantly_outperforms_v20_baseline() -> None:
    """场景 7：评测提分回归断言（seed=42）——v3.2 单表总体 F1/Precision/Recall 均显著高于 v2.0。"""
    v20 = evaluate_v20_baseline(seed=42)
    v32 = evaluate_v32_precision(seed=42)

    assert v32["overall_audit_metrics"]["f1"] > v20["overall_audit_metrics"]["f1"] + 0.15
    assert v32["overall_audit_metrics"]["precision"] > v20["overall_audit_metrics"]["precision"] + 0.15
    assert v32["overall_audit_metrics"]["recall"] > v20["overall_audit_metrics"]["recall"] + 0.15

    # 规则 1 重复报销查全率大幅跃升
    assert v32["rule_metrics"]["duplicate_claims"]["recall"] > v20["rule_metrics"]["duplicate_claims"]["recall"] + 0.40
    # 规则 3 异常尖峰误报数大幅下降
    assert v32["rule_metrics"]["amount_outliers"]["fp"] < v20["rule_metrics"]["amount_outliers"]["fp"] - 10
