"""LedgerGuard v2.1 进阶反舞弊规则与重要性水平降噪自动化测试。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from frontend.api_client import LedgerGuardAPIClient
from src.api import app, get_db_path
from src.rules import (
    detect_amount_outliers,
    detect_keyword_red_flags,
    detect_split_approvals,
    detect_timing_anomalies,
)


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


def test_cross_day_split_detected_with_window_3_but_not_window_1() -> None:
    """场景 1：第 1 天 2600 + 第 3 天 2700，window_days=3 命中，window_days=1 不命中。"""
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
    """场景 2：相隔 4 天在 window_days=3 下不命中；连续 3 笔满足条件不重复刷屏。"""
    # 相隔 4 天（3 月 10 日 -> 3 月 14 日，差值 4 >= 3）不应命中
    far_records = [
        _rec(2, "V010", "2026-03-10", amount="2600.00"),
        _rec(3, "V011", "2026-03-14", amount="2700.00"),
    ]
    assert detect_split_approvals(far_records, window_days=3) == []

    # 连续 3 天各 2600（均在同一个 3 天窗口内），去重后只应产出 1 条涵盖全部 3 笔的告警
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
    """场景 3：120 元的统计异常在 materiality_threshold=0 时命中，设为 500 时被过滤。"""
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

    alerts_500 = detect_amount_outliers(records, materiality_threshold=Decimal("500"))
    assert alerts_500 == []


def test_timing_anomalies_weekend_and_month_end_boundaries() -> None:
    """场景 4：非工作日与大小月/闰年月末突击大额准确命中，正常工作日不误报。"""
    records = [
        # 2026-01-12 周一，正常工作日，不应命中
        _rec(2, "V201", "2026-01-12", amount="3500.00"),
        # 2026-01-17 周六，非工作日，应命中
        _rec(3, "V202", "2026-01-17", amount="800.00"),
        # 2026-02-26 周四（2026 平年 2 月 28 天，最后 3 天为 26/27/28），大额 2500 应命中期末突击
        _rec(4, "V203", "2026-02-26", amount="2500.00"),
        # 2024-02-29 周四（闰年 2 月 29 天，月末最后一天），大额 3000 应命中期末突击
        _rec(5, "V204", "2024-02-29", amount="3000.00"),
        # 2026-01-18 周日但金额 150 < 重要性门槛 500，应被过滤
        _rec(6, "V205", "2026-01-18", amount="150.00"),
    ]

    alerts = detect_timing_anomalies(
        records,
        period_end_days=3,
        period_end_min_amount=Decimal("2000"),
        materiality_threshold=Decimal("500"),
    )
    voucher_ids = [a["voucher_id"] for a in alerts]
    assert voucher_ids == ["V204", "V202", "V203"]
    assert any("非工作日" in r for r in alerts[1]["reasons"])
    assert any("月末最后 3 天" in r for r in alerts[2]["reasons"])


def test_keyword_red_flags_detection_and_no_false_positive() -> None:
    """场景 5：摘要红旗词命中并回传具体触发词，正常摘要不误报。"""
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


def test_api_upload_with_v21_params_and_validation_400(tmp_path: Path) -> None:
    """场景 6：FastAPI 传参集成测试生效，非法参数返回 400。"""
    test_db = tmp_path / "v21_api.db"
    app.dependency_overrides[get_db_path] = lambda: test_db

    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V401,2026-03-10,销售部,差旅住宿,华住集团,2600.00,出差住宿1",
            "V402,2026-03-12,销售部,差旅住宿,华住集团,2700.00,无票补登",
            "V403,2026-01-31,市场部,团队餐饮,外婆家餐饮,3800.00,周末月末聚餐",
        ]
    ).encode("utf-8-sig")

    try:
        with TestClient(app) as client:
            # 合法参数：开启跨 3 天拆单 + 时间异常 + 摘要红旗词
            resp = client.post(
                "/api/v1/audit/upload",
                params={
                    "split_window_days": 3,
                    "materiality_threshold": "500",
                    "enable_timing_rules": True,
                    "enable_keyword_rules": True,
                },
                files={"file": ("v21.csv", csv_bytes, "text/csv")},
            )
            assert resp.status_code == 200
            rule_names = {a["rule_name"] for a in resp.json()["alerts"]}
            assert {"split_approvals_window", "timing_anomalies", "keyword_red_flags"}.issubset(
                rule_names
            )

            # 非法参数 1：split_window_days=0 -> 400
            bad_window = client.post(
                "/api/v1/audit/upload",
                params={"split_window_days": 0},
                files={"file": ("v21.csv", csv_bytes, "text/csv")},
            )
            assert bad_window.status_code == 400

            # 非法参数 2：materiality_threshold=-10 -> 400
            bad_mat = client.post(
                "/api/v1/audit/upload",
                params={"materiality_threshold": "-10"},
                files={"file": ("v21.csv", csv_bytes, "text/csv")},
            )
            assert bad_mat.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_frontend_api_client_forwards_v21_query_params() -> None:
    """场景 7：前端客户端正确透传 v2.1 可选查询参数。"""
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "batch_id": 1,
                "source_file": "demo.csv",
                "total_rows": 1,
                "clean_rows": 1,
                "dirty_rows": 0,
                "alert_count": 0,
                "dirty_records": [],
                "alerts": [],
            },
        )

    client = LedgerGuardAPIClient(
        base_url="http://testserver",
        transport=httpx.MockTransport(handler),
    )
    res = client.upload_audit_csv(
        "demo.csv",
        b"voucher_id,amount\nV1,100",
        split_window_days=3,
        materiality_threshold="500",
        enable_timing_rules=True,
        enable_keyword_rules=True,
    )

    assert res["batch_id"] == 1
    assert captured_params["split_window_days"] == "3"
    assert captured_params["materiality_threshold"] == "500"
    assert captured_params["enable_timing_rules"].lower() == "true"
    assert captured_params["enable_keyword_rules"].lower() == "true"


def test_api_get_batch_expenses_200_and_404(tmp_path: Path) -> None:
    """场景 8：新增 GET /api/v1/batches/{batch_id}/expenses 返回 200 合法流水与 404 不存在批次。"""
    test_db = tmp_path / "v21_expenses.db"
    app.dependency_overrides[get_db_path] = lambda: test_db

    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V501,2026-01-05,行政部,办公用品,得力办公,120.00,日常文具",
            "V502,2026-01-06,销售部,差旅住宿,携程商旅,880.50,出差住宿",
            "V503,2026-01-07,财务部,办公用品,晨光文具,,脏数据漏填",
        ]
    ).encode("utf-8-sig")

    try:
        with TestClient(app) as client:
            up = client.post(
                "/api/v1/audit/upload",
                files={"file": ("exp.csv", csv_bytes, "text/csv")},
            )
            assert up.status_code == 200
            batch_id = up.json()["batch_id"]

            resp_200 = client.get(f"/api/v1/batches/{batch_id}/expenses")
            assert resp_200.status_code == 200
            body = resp_200.json()
            assert body["batch_id"] == batch_id
            assert body["expense_count"] == 2
            assert body["expenses"][0]["voucher_id"] == "V501"
            assert body["expenses"][0]["amount"] == "120.00"
            assert body["expenses"][1]["voucher_id"] == "V502"
            assert body["expenses"][1]["amount"] == "880.50"

            resp_404 = client.get("/api/v1/batches/999999/expenses")
            assert resp_404.status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_risk_exposure_deduplicates_multi_rule_voucher() -> None:
    """场景 9：同一张凭证同时命中两条规则时，涉险金额严格按 voucher_id 去重，绝不重复加总。"""
    from frontend.metrics import calculate_risk_exposure

    expenses = [
        {
            "row_number": 2,
            "voucher_id": "V601",
            "expense_date": "2026-01-31",
            "department": "市场部",
            "category": "团队餐饮",
            "vendor": "西贝莜面村",
            "amount": "10000.00",
            "note": "无票补登",
        },
        {
            "row_number": 3,
            "voucher_id": "V602",
            "expense_date": "2026-01-05",
            "department": "市场部",
            "category": "团队餐饮",
            "vendor": "外婆家餐饮",
            "amount": "2000.00",
            "note": "正常聚餐",
        },
    ]
    # V601 同时命中 大额异常尖峰 + 摘要敏感词红旗 两条规则
    alerts = [
        {
            "rule_name": "amount_outliers",
            "summary": "V601 大额异常",
            "details": {"voucher_id": "V601", "row_number": 2, "amount": "10000.00", "department": "市场部"},
        },
        {
            "rule_name": "keyword_red_flags",
            "summary": "V601 摘要命中无票",
            "details": {"voucher_id": "V601", "row_number": 2, "amount": "10000.00", "department": "市场部"},
        },
    ]

    result = calculate_risk_exposure(expenses, alerts)

    assert result["total_amount"] == Decimal("12000.00")
    # 涉险金额必须是 10000.00，绝不能算成 20000.00！
    assert result["risk_amount"] == Decimal("10000.00")
    assert result["compliant_amount"] == Decimal("2000.00")
    assert result["flagged_voucher_count"] == 1
    assert result["department_breakdown"][0]["risk_amount"] == Decimal("10000.00")
    assert result["department_breakdown"][0]["compliant_amount"] == Decimal("2000.00")


def test_frontend_client_get_batch_expenses_and_priority_card_xss() -> None:
    """场景 10：前端 MockTransport 覆盖 get_batch_expenses，且 Top3 优先卡片转义 XSS。"""
    from frontend.styles import render_priority_risk_card

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/batches/7/expenses":
            return httpx.Response(
                200,
                json={
                    "batch_id": 7,
                    "expense_count": 1,
                    "expenses": [{"voucher_id": "V701", "amount": "200.00"}],
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    client = LedgerGuardAPIClient(
        base_url="http://testserver",
        transport=httpx.MockTransport(handler),
    )
    res = client.get_batch_expenses(7)
    assert res["batch_id"] == 7
    assert res["expense_count"] == 1

    xss = '<script>alert("p")</script>'
    card_html = render_priority_risk_card(xss, "high", xss, xss, xss, "¥100.00", xss)
    assert "<script>" not in card_html
    assert "&lt;script&gt;" in card_html
