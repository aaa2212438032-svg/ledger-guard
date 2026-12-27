"""v3.9 万能账表导入与降级分析引擎离线自动化测试（pytest，0 费用、全离线）。"""

from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import openpyxl
from fastapi.testclient import TestClient

from src.api import app, get_db_path
from src.universal_ingest import (
    detect_header_row,
    extract_mapped_rows_and_summaries,
    infer_column_mapping,
    normalize_amount_str,
    normalize_date_str,
    read_tabular_sheets,
)


def _make_messy_multisheet_xlsx_bytes() -> bytes:
    """多 Sheet + 前 3 行装饰抬头 + 合并单元格 + 底部合计行。"""
    wb = openpyxl.Workbook()
    ws_cover = wb.active
    ws_cover.title = "封面说明"
    ws_cover.append(["2026年费用台账导出说明"])
    ws_cover.append(["本页仅作说明"])

    ws = wb.create_sheet(title="费用明细表")
    ws.append(["XX集团有限公司 费用报销明细表"])
    ws.append(["期间：2026年11月"])
    ws.append([""])
    # 第 4 行（0-indexed = 3）为真正表头
    ws.append(["凭证字号", "记账日期", "成本中心", "会计科目", "客商名称", "含税金额", "费用说明"])
    ws.append(["V-101", "2026年11月08日", "市场部", "差旅住宿", "携程商旅", "¥1,280.00", "出差住宿"])
    ws.append([None, "2026/11/09", None, "办公用品", "得力办公", "500.00", "打印纸"])
    ws.append([None, "2026.11.10", None, "快递物流", "顺丰速运", "(200.00)", "退回运费"])
    # 合并 A5:A7 和 C5:C7
    ws.merge_cells("A5:A7")
    ws.merge_cells("C5:C7")
    # 汇总行
    ws.append(["合计", "", "", "", "", "1,580.00", "共 3 笔"])

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def test_multisheet_merged_cells_header_and_summary_reconciliation() -> None:
    """场景 1：多 Sheet + 装饰抬头 + 合并单元格展开 + 合计行剥离与表内勾稽差额 0.00。"""
    data = _make_messy_multisheet_xlsx_bytes()
    parsed = read_tabular_sheets(data, filename="messy.xlsx")
    assert parsed["detected_format"] == "xlsx"
    assert parsed["recommended_sheet"] == "费用明细表"

    ws = next(s for s in parsed["sheets"] if s["name"] == "费用明细表")
    assert ws["has_merged_cells"] is True
    hdr_idx = detect_header_row(ws["rows"], file_kind="expense")
    assert hdr_idx == 3

    headers = ws["rows"][hdr_idx]
    mapping_sug = infer_column_mapping(headers, ws["rows"][hdr_idx + 1 : hdr_idx + 4], file_kind="expense")
    flat_map = {k: v["source_col"] for k, v in mapping_sug.items() if v["source_col"]}
    extracted = extract_mapped_rows_and_summaries(ws["rows"], hdr_idx, flat_map, file_kind="expense")

    # 合并单元格已填充
    assert len(extracted["raw_records"]) == 3
    assert extracted["raw_records"][1][1]["voucher_id"] == "V-101"
    assert extracted["raw_records"][2][1]["department"] == "市场部"

    # 汇总行已剥离且试算差额 0.00
    tr = extracted["table_reconciliation"]
    assert tr["summary_row_count"] == 1
    assert tr["source_total"] == "1580.00"
    assert tr["parsed_total"] == "1580.00"
    assert tr["diff_amount"] == "0.00"


def test_value_normalization_and_debit_credit_split() -> None:
    """场景 2：奇葩金额、会计括号负数、尾置负号、中文/序列号日期与借贷分列。"""
    assert normalize_amount_str("(1,280.00)") == "-1280.00"
    assert normalize_amount_str("500.00-") == "-500.00"
    assert normalize_amount_str("¥12,345.67") == "12345.67"
    assert normalize_amount_str("RMB 88.5") == "88.50"
    assert normalize_date_str("2026年11月08日") == "2026-11-08"
    assert normalize_date_str("2026/3/5") == "2026-03-05"
    assert normalize_date_str("20261108") == "2026-11-08"
    # Excel 序列号 46023 -> 2026-01-01
    assert normalize_date_str("46023") == "2026-01-01"

    rows = [
        ["日期", "借方金额", "贷方金额"],
        ["2026年11月08日", "1,000.00", ""],
        ["2026年11月09日", "", "200.00"],
    ]
    ext = extract_mapped_rows_and_summaries(
        rows,
        0,
        {"expense_date": "日期", "debit_amount": "借方金额", "credit_amount": "贷方金额"},
        file_kind="expense",
    )
    assert ext["raw_records"][0][1]["amount"] == "1000.00"
    assert ext["raw_records"][1][1]["amount"] == "-200.00"


def test_gb18030_tsv_and_html_disguised_xls() -> None:
    """场景 3：GB18030 编码 TSV 与 HTML 伪装 .xls 无乱码解析。"""
    tsv_text = "凭证号\t日期\t金额\nV1\t2026-03-05\t120.50\n"
    tsv_parsed = read_tabular_sheets(tsv_text.encode("gb18030"), filename="export.tsv")
    assert tsv_parsed["detected_format"] == "tsv"
    assert tsv_parsed["sheets"][0]["rows"][1][0] == "V1"

    html_xls = (
        "<html><body><table>"
        "<tr><th>凭证号</th><th>部门</th><th>金额</th></tr>"
        "<tr><td>H-01</td><td rowspan='2'>销售部</td><td>300.00</td></tr>"
        "<tr><td>H-02</td><td>400.00</td></tr>"
        "</table></body></html>"
    ).encode("utf-8")
    html_parsed = read_tabular_sheets(html_xls, filename="oa_export.xls")
    assert html_parsed["detected_format"] == "html_xls"
    rows = html_parsed["sheets"][0]["rows"]
    assert len(rows) == 3
    assert rows[2][1] == "销售部"  # rowspan 展开


def test_legacy_xls_mock_xlrd() -> None:
    """场景 4：老版二进制 .xls 魔数识别与 xlrd 兼容读取（mock xlrd 验证日期序列转换）。"""
    class _FakeCell:
        def __init__(self, ctype: int, value: object) -> None:
            self.ctype = ctype
            self.value = value

    class _FakeSheet:
        name = "Sheet1"
        visibility = 0
        nrows = 2
        ncols = 2

        def cell(self, r: int, c: int) -> _FakeCell:
            if r == 0:
                return _FakeCell(1, ["日期", "金额"][c])
            return _FakeCell(3, 46023.0) if c == 0 else _FakeCell(2, 888.5)

    class _FakeWB:
        nsheets = 1
        datemode = 0

        def sheet_by_index(self, _idx: int) -> _FakeSheet:
            return _FakeSheet()

    fake_bytes = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1" + b"\x00" * 32
    with patch("xlrd.open_workbook", return_value=_FakeWB()), patch(
        "xlrd.xldate_as_tuple", return_value=(2026, 1, 1, 0, 0, 0)
    ):
        parsed = read_tabular_sheets(fake_bytes, filename="legacy.xls")
        assert parsed["detected_format"] == "xls"
        assert parsed["sheets"][0]["rows"][1] == ["2026-01-01", "888.5"]


def test_degraded_two_column_analysis_and_template_reuse(tmp_path: Path) -> None:
    """场景 5 & 6：仅含 日期+金额 2 列可降级入库分析；保存模板后二次上传自动命中。"""
    db_path = tmp_path / "v39_ingest.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        csv_bytes = "发生时间,实报\n2026-03-07,1000.00\n2026-03-09,200.00\n".encode("utf-8-sig")

        # 预览
        ins = client.post(
            "/api/v1/ingest/inspect",
            files={"file": ("minimal.csv", csv_bytes, "text/csv")},
            params={"file_kind": "expense"},
        )
        assert ins.status_code == 200, ins.text
        ins_body = ins.json()
        assert ins_body["headers"] == ["发生时间", "实报"]

        # 提交并保存模板
        mapping = {"expense_date": "发生时间", "amount": "实报"}
        com = client.post(
            "/api/v1/ingest/commit",
            files={"file": ("minimal.csv", csv_bytes, "text/csv")},
            data={
                "sheet_name": ins_body["selected_sheet"],
                "header_row_index": str(ins_body["header_row_index"]),
                "column_mapping_json": json.dumps(mapping, ensure_ascii=False),
                "save_template_name": "极简报销表",
            },
        )
        assert com.status_code == 200, com.text
        c_body = com.json()
        assert c_body["clean_rows"] == 2
        assert len(c_body["skipped_procedures"]) >= 2
        # 周末 2026-03-07 应检出非工作日异常
        assert any(a["rule_name"] == "timing_anomalies" for a in c_body["alerts"])

        # 模板列表可查且二次 inspect 自动命中 HIGH 置信度
        tpls = client.get("/api/v1/ingest/templates")
        assert tpls.status_code == 200
        assert any(t["template_name"] == "极简报销表" for t in tpls.json()["templates"])

        ins2 = client.post(
            "/api/v1/ingest/inspect",
            files={"file": ("minimal2.csv", csv_bytes, "text/csv")},
            params={"file_kind": "expense"},
        )
        assert ins2.status_code == 200
        b2 = ins2.json()
        assert b2["matched_template"] is not None
        assert b2["matched_template"]["template_name"] == "极简报销表"
        assert b2["mapping_suggestions"]["amount"]["confidence"] == "HIGH"
    finally:
        app.dependency_overrides.clear()


def test_frontend_architecture_guard_v39() -> None:
    """场景 7：全量 frontend/ 零 import src 守卫。"""
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content
        assert "from src" not in content
