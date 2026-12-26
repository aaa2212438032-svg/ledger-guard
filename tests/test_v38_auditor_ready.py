"""v3.8 审计实务补全与人性化终极收口离线自动化测试（pytest，0 费用、全离线）。"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from docx import Document
from fastapi.testclient import TestClient

from frontend.demo_data import (
    build_bank_template_xlsx_bytes,
    build_expense_template_xlsx_bytes,
)
from frontend.styles import render_big4_executive_strip, render_memo_header
from src.api import app, get_db_path
from src.cleaner import load_and_clean_excel
from src.reconciler import parse_bank_statements_excel
from src.rules import detect_timing_anomalies, pair_and_net_reversals

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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


def test_chinese_header_expense_and_bank_xlsx_end_to_end(tmp_path: Path) -> None:
    """场景 1 & 2：中文表头 .xlsx 报销表与银行对账单端到端清洗、勾稽与试算平衡。"""
    db_path = tmp_path / "v38_cn.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        exp_bytes = _xlsx_bytes(
            ["凭证号", "记账日期", "部门", "科目名称", "往来单位", "借方金额", "摘要"],
            [
                ["VC-1", date(2026, 3, 5), "研发部", "云服务费", "阿里云计算", 2000.00, "三月账单"],
                ["VC-2", date(2026, 3, 6), "行政部", "办公用品", "得力办公", 350.00, "文具采购"],
            ],
        )
        up = client.post(
            "/api/v1/audit/upload",
            files={"file": ("cn_expenses.xlsx", exp_bytes, _XLSX_MIME)},
        )
        assert up.status_code == 200, up.text
        body = up.json()
        assert body["clean_rows"] == 2
        assert body["dirty_rows"] == 0
        batch_id = body["batch_id"]

        bank_bytes = _xlsx_bytes(
            ["流水号", "交易日期", "对方户名", "支出金额", "关联凭证号", "附言"],
            [
                ["BL-1", date(2026, 3, 5), "阿里云计算", 2000.00, "VC-1", "对公付款"],
                ["BL-2", date(2026, 3, 7), "得力办公", 350.00, "", "网银代付"],
            ],
        )
        rec = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            files={"file": ("cn_bank.xlsx", bank_bytes, _XLSX_MIME)},
        )
        assert rec.status_code == 200, rec.text
        r_body = rec.json()
        assert r_body["summary"]["matched_count"] == 2
        assert r_body["summary"]["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()


def test_red_ink_reversal_prevents_false_duplicate_and_keeps_compat(tmp_path: Path) -> None:
    """场景 3：红字冲销 1 对 1 对冲消除重复误报，默认 allow_reversals=False 兼容旧行为。"""
    db_path = tmp_path / "v38_rev.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        exp_bytes = _xlsx_bytes(
            ["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"],
            [
                ["R1", date(2026, 3, 5), "销售部", "差旅住宿", "携程商旅", 1280.00, "首次入账"],
                ["R2", date(2026, 3, 5), "销售部", "差旅住宿", "携程商旅", 1280.00, "重新入账"],
                ["R3", date(2026, 3, 6), "销售部", "差旅住宿", "携程商旅", -1280.00, "红字冲回首次入账"],
                ["R4", date(2026, 3, 8), "财务部", "办公用品", "京东企业购", -200.00, "无原单退款"],
            ],
        )

        # 旧默认行为：负数当脏数据，R1+R2 报重复
        res_old = client.post(
            "/api/v1/audit/upload",
            files={"file": ("rev_old.xlsx", exp_bytes, _XLSX_MIME)},
        )
        assert res_old.status_code == 200
        old_body = res_old.json()
        assert old_body["dirty_rows"] == 2
        assert old_body["alert_count"] == 1

        # 开启 allow_reversals=True：R1 与 R3 对冲，不再误报重复；R4 进入 unmatched_reversals
        res_new = client.post(
            "/api/v1/audit/upload",
            files={"file": ("rev_new.xlsx", exp_bytes, _XLSX_MIME)},
            params={"allow_reversals": True},
        )
        assert res_new.status_code == 200
        new_body = res_new.json()
        assert new_body["dirty_rows"] == 0
        assert new_body["alert_count"] == 0
        assert len(new_body["reversal_pairs"]) == 1
        assert new_body["reversal_pairs"][0]["reversal_voucher_id"] == "R3"
        assert len(new_body["unmatched_reversals"]) == 1
        assert new_body["unmatched_reversals"][0]["voucher_id"] == "R4"
    finally:
        app.dependency_overrides.clear()


def test_configurable_split_threshold(tmp_path: Path) -> None:
    """场景 4：可配置审批权限线 split_threshold=2000 检出 1200+1100，默认 5000 不触发。"""
    db_path = tmp_path / "v38_split.db"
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
    """场景 5：差旅类非工作日豁免不影响周末办公用品与月末大额检查。"""
    records = [
        # 2026-03-07 是周六
        {
            "voucher_id": "T1",
            "row_number": 2,
            "expense_date": "2026-03-07",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "携程商旅",
            "amount": Decimal("800.00"),
        },
        {
            "voucher_id": "T2",
            "row_number": 3,
            "expense_date": "2026-03-07",
            "department": "行政部",
            "category": "办公用品",
            "vendor": "得力办公",
            "amount": Decimal("800.00"),
        },
        # 2026-03-31 月末大额差旅（仍应被月末规则检出）
        {
            "voucher_id": "T3",
            "row_number": 4,
            "expense_date": "2026-03-31",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "携程商旅",
            "amount": Decimal("3500.00"),
        },
    ]
    alerts = detect_timing_anomalies(records, exempt_travel_weekend=True)
    hit_ids = [a["voucher_id"] for a in alerts]
    assert "T1" not in hit_ids
    assert "T2" in hit_ids
    assert "T3" in hit_ids


def test_list_batches_api_order_and_review_counts(tmp_path: Path) -> None:
    """场景 6：GET /api/v1/batches 返回降序批次列表、告警数与已复核数。"""
    db_path = tmp_path / "v38_list.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        b1 = _xlsx_bytes(
            ["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"],
            [
                ["A1", date(2026, 3, 5), "销售部", "差旅住宿", "携程", 1000.00, "x"],
                ["A2", date(2026, 3, 5), "销售部", "差旅住宿", "携程", 1000.00, "y"],
            ],
        )
        r1 = client.post("/api/v1/audit/upload", files={"file": ("first.xlsx", b1, _XLSX_MIME)}).json()
        alert_id = r1["alerts"][0]["id"]
        client.patch(
            f"/api/v1/alerts/{alert_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "已确认"},
        )
        r2 = client.post("/api/v1/audit/upload", files={"file": ("second.xlsx", b1, _XLSX_MIME)}).json()

        listed = client.get("/api/v1/batches")
        assert listed.status_code == 200
        batches = listed.json()["batches"]
        assert len(batches) == 2
        assert batches[0]["id"] == r2["batch_id"]
        assert batches[0]["reviewed_count"] == 0
        assert batches[1]["id"] == r1["batch_id"]
        assert batches[1]["alert_count"] == 1
        assert batches[1]["reviewed_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_export_report_docx_endpoint() -> None:
    """场景 7：POST /api/v1/reports/export-docx 返回有效 Word 文档且含核心内容。"""
    client = TestClient(app)
    payload = {
        "batch_id": 12,
        "source_file": "demo_expenses.xlsx",
        "generated_at": "2026-12-26T15:30:00+00:00",
        "report_markdown": "Fallback markdown",
        "live_review_summary": {"F-01": "确认发现 1 · 待复核 1"},
        "structured_report": {
            "executive_summary": {
                "report_no": "LG-IA-2026-0012",
                "overall_rating": "需改进",
                "total_score": 18,
                "legal_total_amount": "50000.00",
                "dedup_risk_amount": "12000.00",
                "risk_exposure_ratio": "24.0%",
            },
            "management_summary": "本次审计共发现 1 项高风险控制缺陷。",
            "findings": [
                {
                    "finding_id": "F-01",
                    "title": "差旅费用重复入账",
                    "rating": "High",
                    "score": 10,
                    "control_area": "票据审核控制",
                    "total_finding_amount": "2560.00",
                    "criteria": "同一业务不得重复报销。",
                    "cause": "缺乏自动查重机制。",
                    "effect": "造成资金重复流出。",
                    "recommendation": "追回款项并启用硬拦截。",
                    "alert_ids": [1, 2],
                    "observation_rows": [
                        {"voucher_id": "V1", "date": "2026-03-05", "vendor": "携程商旅", "amount": "1280.00"}
                    ],
                }
            ],
            "action_plan": [
                {
                    "finding_id": "F-01",
                    "rating": "High",
                    "title": "差旅费用重复入账",
                    "owner": "财务经理",
                    "due_date": "2 个工作日内",
                }
            ],
            "positive_observations": ["数据完整性良好。"],
            "scope_and_limitations": "本报告仅覆盖上传的电子明细。",
        },
    }
    resp = client.post("/api/v1/reports/export-docx", json=payload)
    assert resp.status_code == 200
    assert "wordprocessingml.document" in resp.headers.get("content-type", "")

    doc = Document(io.BytesIO(resp.content))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    for tbl in doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                all_text += "\n" + cell.text
    assert "LG-IA-2026-0012" in all_text
    assert "需改进" in all_text
    assert "差旅费用重复入账" in all_text
    assert "确认发现 1 · 待复核 1" in all_text


def test_templates_header_cleanup_and_architecture_guard(tmp_path: Path) -> None:
    """场景 8：标准模板无损读取 + 报告抬头无模型名/机构名 + frontend 零 import src。"""
    exp_path = tmp_path / "tpl_e.xlsx"
    exp_path.write_bytes(build_expense_template_xlsx_bytes())
    ce, de = load_and_clean_excel(exp_path)
    assert len(ce) == 2 and len(de) == 0

    bank_path = tmp_path / "tpl_b.xlsx"
    bank_path.write_bytes(build_bank_template_xlsx_bytes())
    cb, db = parse_bank_statements_excel(bank_path)
    assert len(cb) == 2 and len(db) == 0

    hdr = render_memo_header(1, "demo.xlsx", "deepseek-chat", "2026-12-26 21:00")
    assert "deepseek-chat" not in hdr
    assert "引擎" not in hdr

    strip = render_big4_executive_strip(
        {
            "executive_summary": {
                "overall_rating": "满意",
                "overall_rating_en": "Satisfactory",
                "total_score": 0,
                "rating_counts": {"critical": 0, "high": 0, "medium": 0, "low": 0},
                "legal_total_amount": "1000.00",
                "dedup_risk_amount": "0.00",
                "risk_exposure_ratio": "0.0%",
            }
        }
    )
    assert "PwC" not in strip

    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content
        assert "from src" not in content
