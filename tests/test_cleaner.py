"""数据清洗、中文/Excel 表头兼容、红字冲销及日历/隐形字符加固测试套件。"""

from __future__ import annotations

import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import openpyxl
from fastapi.testclient import TestClient

from src.api import app, get_db_path
from src.cleaner import clean_rows
from src.rules import detect_duplicate_claims
from src.universal_ingest import normalize_amount_str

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


def _make_expense_xlsx_bytes() -> bytes:
    return _xlsx_bytes(
        ["voucher_id", "expense_date", "department", "category", "vendor", "amount", "note"],
        [
            ["VX-001", date(2026, 3, 5), "销售部", "差旅住宿", "携程商旅", 1280.00, "正常出差"],
            ["VX-002", datetime(2026, 3, 5, 14, 30), "销售部", "差旅住宿", "携程商旅", 1280.00, "同日重复"],
            [None, None, None, None, None, None, None],
            ["VX-003", date(2026, 3, 6), "行政部", "办公用品", "得力办公", 360.50, "文具采购"],
            ["VX-004", date(2026, 3, 7), "财务部", "快递物流", "顺丰速运", -50.00, "负数问题行"],
        ],
    )


def _make_bank_xlsx_bytes() -> bytes:
    return _xlsx_bytes(
        ["bank_tx_id", "tx_date", "counterparty", "amount", "ref_voucher_id", "memo"],
        [
            ["BX-001", date(2026, 3, 5), "携程商旅", 1280.00, "VX-001", "正常付款"],
            ["BX-002", datetime(2026, 3, 8, 9, 0), "得力办公", 360.50, "", "容差清算"],
        ],
    )


def test_dirty_records_missing_or_negative_amount() -> None:
    """金额缺失或为负数时，能准确隔离到 dirty_records 并附带原因。"""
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
    """正常且不重复的记录不会误报。"""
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


def test_expense_xlsx_upload_and_reconcile_end_to_end(tmp_path: Path) -> None:
    """.xlsx 报销明细上传与 .xlsx 银行对账单上传端到端闭环。"""
    db_path = tmp_path / "xlsx_e2e.db"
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
        assert body["alert_count"] == 1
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
    """上传非法后缀或损坏的 .xlsx 均礼貌返回 HTTP 400。"""
    db_path = tmp_path / "xlsx_err.db"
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


def test_chinese_header_expense_and_bank_xlsx_end_to_end(tmp_path: Path) -> None:
    """中文表头 .xlsx 报销表与银行对账单端到端清洗、勾稽与试算平衡。"""
    db_path = tmp_path / "cn_headers.db"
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
    """红字冲销 1 对 1 对冲消除重复误报，默认 allow_reversals=False 保持兼容。"""
    db_path = tmp_path / "reversals.db"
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

        res_old = client.post(
            "/api/v1/audit/upload",
            files={"file": ("rev_old.xlsx", exp_bytes, _XLSX_MIME)},
        )
        assert res_old.status_code == 200
        old_body = res_old.json()
        assert old_body["dirty_rows"] == 2
        assert old_body["alert_count"] == 1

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


def test_invalid_calendar_date_quarantined_and_zero_width_space_cleaned() -> None:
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
