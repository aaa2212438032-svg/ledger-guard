"""v3.7 审计作业人性化改造与体验收口离线自动化测试（pytest，0 费用）。"""

from __future__ import annotations

import io
from datetime import date, datetime
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from frontend.demo_data import (
    build_bank_template_xlsx_bytes,
    build_expense_template_xlsx_bytes,
)
from frontend.metrics import summarize_finding_review_status
from frontend.styles import render_big4_executive_strip, render_memo_header
from src.api import app, get_db_path
from src.cleaner import load_and_clean_excel
from src.reconciler import parse_bank_statements_excel

_XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _make_expense_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"])
    ws.append(["VX-001", date(2026, 3, 5), "销售部", "差旅住宿", "携程商旅", 1280.00, "正常出差"])
    ws.append(["VX-002", datetime(2026, 3, 5, 14, 30), "销售部", "差旅住宿", "携程商旅", 1280.00, "同日重复"])
    ws.append([None, None, None, None, None, None, None])  # 全空行应跳过
    ws.append(["VX-003", date(2026, 3, 6), "行政部", "办公用品", "得力办公", 360.50, "文具采购"])
    ws.append(["VX-004", date(2026, 3, 7), "财务部", "快递物流", "顺丰速运", -50.00, "负数问题行"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_bank_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["bank_tx_id", "tx_date", "counterparty", "amount", "ref_voucher_id", "memo"])
    ws.append(["BX-001", date(2026, 3, 5), "携程商旅", 1280.00, "VX-001", "正常付款"])
    ws.append(["BX-002", datetime(2026, 3, 8, 9, 0), "得力办公", 360.50, "", "容差清算"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_expense_xlsx_upload_and_reconcile_end_to_end(tmp_path: Path) -> None:
    """场景 1 & 2：.xlsx 报销明细上传与 .xlsx 银行对账单上传端到端闭环。"""
    db_path = tmp_path / "v37_test.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        up = client.post(
            "/api/v1/audit/upload",
            files={"file": ("expenses.xlsx", _make_expense_xlsx_bytes(), _XLSX_MIME)},
        )
        assert up.status_code == 200, up.text
        body = up.json()
        assert body["clean_rows"] == 3
        assert body["dirty_rows"] == 1
        assert body["alert_count"] == 1  # 1 组重复报销
        batch_id = body["batch_id"]

        rec = client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            files={"file": ("bank.xlsx", _make_bank_xlsx_bytes(), _XLSX_MIME)},
            params={"date_tolerance_days": 3},
        )
        assert rec.status_code == 200, rec.text
        r_body = rec.json()
        assert r_body["summary"]["matched_count"] == 2
        assert r_body["summary"]["book_only_count"] == 1
        assert r_body["summary"]["is_balanced"] is True
    finally:
        app.dependency_overrides.clear()


def test_invalid_extension_and_corrupted_xlsx_return_400(tmp_path: Path) -> None:
    """场景 3：上传非法后缀或损坏的 .xlsx 均礼貌返回 HTTP 400。"""
    db_path = tmp_path / "v37_err.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        bad_ext = client.post(
            "/api/v1/audit/upload",
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert bad_ext.status_code == 400

        corrupt = client.post(
            "/api/v1/audit/upload",
            files={"file": ("broken.xlsx", b"not-a-real-zip-xlsx", _XLSX_MIME)},
        )
        assert corrupt.status_code == 400

        # 建一个合法批次用于测银行对账损坏文件
        up = client.post(
            "/api/v1/audit/upload",
            files={"file": ("ok.xlsx", _make_expense_xlsx_bytes(), _XLSX_MIME)},
        )
        bid = up.json()["batch_id"]

        corrupt_bank = client.post(
            f"/api/v1/batches/{bid}/reconcile",
            files={"file": ("broken_bank.xlsx", b"corrupted", _XLSX_MIME)},
        )
        assert corrupt_bank.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_template_xlsx_bytes_parseable_by_backend(tmp_path: Path) -> None:
    """场景 4：前端生成的两个 .xlsx 标准模板可被后端解析器零报错读取。"""
    exp_path = tmp_path / "tpl_exp.xlsx"
    exp_path.write_bytes(build_expense_template_xlsx_bytes())
    clean_e, dirty_e = load_and_clean_excel(exp_path)
    assert len(clean_e) == 2
    assert len(dirty_e) == 0

    bank_path = tmp_path / "tpl_bank.xlsx"
    bank_path.write_bytes(build_bank_template_xlsx_bytes())
    clean_b, dirty_b = parse_bank_statements_excel(bank_path)
    assert len(clean_b) == 2
    assert len(dirty_b) == 0


def test_action_plan_live_review_status_and_header_cleanup() -> None:
    """场景 5：行动计划表实时复核状态汇总、报告抬头无模型代号/第三方机构名、前端零 import src。"""
    alerts = [
        {"id": 1, "review_status": "PENDING"},
        {"id": 2, "review_status": "CONFIRMED"},
        {"id": 3, "review_status": "FALSE_POSITIVE"},
    ]
    assert summarize_finding_review_status([1], alerts) == "待复核"
    assert summarize_finding_review_status([1, 2], alerts) == "确认发现 1 · 待复核 1"
    assert summarize_finding_review_status([2, 3], alerts) == "已全部复核"

    hdr = render_memo_header(
        batch_id=7,
        source_file="demo.xlsx",
        model_name="deepseek-chat",
        human_ts="2026-12-26 21:00",
        verification={"status": "PASSED", "checked_vouchers_count": 2, "checked_amounts_count": 2},
    )
    assert "deepseek-chat" not in hdr
    assert "引擎" not in hdr

    strip = render_big4_executive_strip(
        {
            "executive_summary": {
                "overall_rating": "需改进",
                "overall_rating_en": "Needs Improvement",
                "total_score": 18,
                "rating_counts": {"critical": 0, "high": 1, "medium": 2, "low": 2},
                "legal_total_amount": "10000.00",
                "dedup_risk_amount": "2500.00",
                "risk_exposure_ratio": "25.0%",
            }
        }
    )
    assert "PwC" not in strip

    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content
        assert "from src" not in content
