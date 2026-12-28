"""结构化专项内部审计报告、Excel 底稿、Word 报告、分部门问询单与一证多行汇总测试套件。"""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path

import openpyxl
from docx import Document
from fastapi.testclient import TestClient

from src.api import app, get_db_path, get_llm_client
from src.audit_report_builder import (
    build_structured_audit_report,
    map_overall_rating,
    render_standard_audit_markdown,
)
from src.exporter import _collect_rows_by_department
from src.llm_client import LLMConfigError, LLMServiceError
from src.report_docx import build_audit_report_docx_bytes
from src.reporter import _build_executive_summary, build_report_prompts, generate_batch_report
from src.workpaper import _compute_dedup_risk_amount


class _FakeLLMClient:
    def __init__(
        self,
        response_text: str = "## 风险简报\n- 检测到疑似重复报销 [凭证 V002、V003 / 第 3、4 行]",
        error: Exception | None = None,
        model_name: str = "fake-llm",
    ) -> None:
        self._response_text = response_text
        self._error = error
        self._model_name = model_name
        self.call_count = 0

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.call_count += 1
        if self._error is not None:
            raise self._error
        return self._response_text


class _SlotFakeLLM:
    def __init__(self, payload: dict) -> None:
        self._text = json.dumps(payload, ensure_ascii=False)
        self.call_count = 0
        self.last_system_prompt = ""
        self.last_user_prompt = ""

    @property
    def model_name(self) -> str:
        return "slot-fake-llm"

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.call_count += 1
        self.last_system_prompt = system_prompt
        self.last_user_prompt = user_prompt
        return self._text


def _build_dirty_csv_bytes() -> bytes:
    return "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V001,2026-01-10,行政部,办公用品,晨光文具,,金额缺失",
            "V002,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,出差住宿",
            "V003,2026-01-12,销售部,差旅住宿,携程商旅,1280.00,重复报销",
            "V004,2026-02-01,市场部,办公用品,齐心办公,2600.00,拆单1",
            "V005,2026-02-01,市场部,办公用品,齐心办公,2700.00,拆单2",
        ]
    ).encode("utf-8-sig")


def _build_clean_csv_bytes() -> bytes:
    return "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            "V101,2026-01-05,研发部,云与软件服务,阿里云计算,500.00,测试环境月费",
            "V102,2026-01-06,行政部,办公用品,得力办公,120.00,打印纸采购",
        ]
    ).encode("utf-8-sig")


def _make_client(tmp_path: Path, fake_llm: _FakeLLMClient):
    test_db = tmp_path / "report_test.db"
    app.dependency_overrides[get_db_path] = lambda: test_db
    app.dependency_overrides[get_llm_client] = lambda: fake_llm
    return TestClient(app)


def _structured_ctx():
    batch_info = {
        "id": 21,
        "source_file": "sample_expenses.csv",
        "imported_at": "2026-12-26T10:00:00+00:00",
        "total_rows": 200,
        "clean_rows": 197,
        "dirty_rows": 3,
    }
    summary = [
        {"department": "市场部", "expense_count": 10, "total_amount": Decimal("20000.00")},
        {"department": "销售部", "expense_count": 10, "total_amount": Decimal("10000.00")},
    ]
    alerts = [
        {
            "id": 1,
            "rule_name": "duplicate_claims",
            "summary": "重复报销 1280.00",
            "details": {"fingerprint": {"amount": Decimal("1280.00")}, "voucher_ids": ["V1", "V2"], "row_numbers": [2, 3]},
            "review_status": "CONFIRMED",
        },
        {
            "id": 2,
            "rule_name": "split_approvals",
            "summary": "同日拆单 5200.00",
            "details": {"total_amount": Decimal("5200.00"), "voucher_ids": ["V3", "V4"], "row_numbers": [4, 5]},
            "review_status": "PENDING",
        },
        {
            "id": 3,
            "rule_name": "split_approvals_window",
            "summary": "跨日拆单 5300.00",
            "details": {"total_amount": Decimal("5300.00"), "voucher_ids": ["V5", "V6"], "row_numbers": [6, 7]},
            "review_status": "PENDING",
        },
    ]
    expenses = [
        {"voucher_id": "V1", "department": "销售部", "vendor": "携程商旅", "expense_date": "2026-01-12", "amount": Decimal("1280.00")},
        {"voucher_id": "V2", "department": "销售部", "vendor": "携程商旅", "expense_date": "2026-01-12", "amount": Decimal("1280.00")},
        {"voucher_id": "V3", "department": "市场部", "vendor": "阿里云计算", "expense_date": "2026-02-01", "amount": Decimal("2600.00")},
        {"voucher_id": "V4", "department": "市场部", "vendor": "阿里云计算", "expense_date": "2026-02-01", "amount": Decimal("2600.00")},
        {"voucher_id": "V5", "department": "市场部", "vendor": "飞书企业版", "expense_date": "2026-03-10", "amount": Decimal("2700.00")},
        {"voucher_id": "V6", "department": "市场部", "vendor": "飞书企业版", "expense_date": "2026-03-12", "amount": Decimal("2600.00")},
    ]
    reconciliation = {
        "summary": {
            "match_rate": 95.0,
            "book_total": Decimal("30000.00"),
            "bank_total": Decimal("28720.00"),
            "book_only_count": 1,
            "book_only_amount": Decimal("1280.00"),
            "bank_only_count": 0,
            "bank_only_amount": Decimal("0.00"),
            "mismatch_count": 0,
        },
        "items": [
            {
                "match_status": "BOOK_ONLY",
                "voucher_id": "V2",
                "expense_date": "2026-01-12",
                "vendor": "携程商旅",
                "book_amount": Decimal("1280.00"),
                "bank_amount": Decimal("0.00"),
                "diff_amount": Decimal("1280.00"),
                "match_note": "有账无银",
            }
        ],
    }
    return batch_info, summary, alerts, expenses, reconciliation


def test_build_report_prompts_contains_rules_and_exact_evidence() -> None:
    """纯函数 Prompt 组装包含防重算与行号溯源规则，并准确写入真实证据。"""
    batch_info = {
        "id": 7,
        "source_file": "sample.csv",
        "imported_at": "2026-12-24T00:00:00+00:00",
        "total_rows": 10,
        "clean_rows": 9,
        "dirty_rows": 1,
    }
    summary = [
        {"department": "市场部", "expense_count": 2, "total_amount_cents": 530000, "total_amount": Decimal("5300.00")}
    ]
    alerts = [
        {
            "rule_name": "split_approvals",
            "summary": "2026-02-01 市场部 齐心办公 2 笔合计 5300.00",
            "details": {"total_amount": Decimal("5300.00"), "voucher_ids": ["V004", "V005"], "row_numbers": [5, 6]},
        }
    ]
    system_prompt, user_prompt = build_report_prompts(batch_info, summary, alerts)
    assert "严禁重新计算" in system_prompt
    assert "凭证号" in system_prompt and "原始行号" in system_prompt
    assert "本批次未检出规则异常" in system_prompt
    assert "5300.00" in user_prompt
    assert "V004" in user_prompt and "V005" in user_prompt


def test_generate_report_success_200(tmp_path: Path) -> None:
    """带异常 CSV 生成报告返回 200，evidence_refs 准确且只调用 1 次假模型。"""
    fake_llm = _FakeLLMClient()
    client = _make_client(tmp_path, fake_llm)
    try:
        upload_resp = client.post(
            "/api/v1/audit/upload",
            files={"file": ("dirty.csv", _build_dirty_csv_bytes(), "text/csv")},
        )
        batch_id = upload_resp.json()["batch_id"]

        report_resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert report_resp.status_code == 200
        body = report_resp.json()
        assert body["batch_id"] == batch_id
        assert body["alert_count"] == 2
        assert len(body["evidence_refs"]) == 2
        assert fake_llm.call_count == 1
        assert body["evidence_refs"][0]["voucher_ids"] == ["V002", "V003"]
        assert body["evidence_refs"][1]["voucher_ids"] == ["V004", "V005"]
    finally:
        app.dependency_overrides.clear()


def test_generate_report_clean_batch_200(tmp_path: Path) -> None:
    """无异常账单生成报告返回 200，alert_count=0 且 evidence_refs=[]。"""
    fake_llm = _FakeLLMClient(response_text="本批次未检出规则异常")
    client = _make_client(tmp_path, fake_llm)
    try:
        batch_id = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        ).json()["batch_id"]

        report_resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert report_resp.status_code == 200
        body = report_resp.json()
        assert body["alert_count"] == 0
        assert body["evidence_refs"] == []
        assert body["report_markdown"] == "本批次未检出规则异常"
    finally:
        app.dependency_overrides.clear()


def test_generate_report_nonexistent_batch_404_no_llm_call(tmp_path: Path) -> None:
    """不存在的 batch_id 先返回 404，假模型调用次数为 0。"""
    fake_llm = _FakeLLMClient()
    client = _make_client(tmp_path, fake_llm)
    try:
        assert client.post("/api/v1/batches/999999/report").status_code == 404
        assert fake_llm.call_count == 0
    finally:
        app.dependency_overrides.clear()


def test_generate_report_missing_api_key_returns_503(tmp_path: Path) -> None:
    """缺少 API Key（LLMConfigError）时返回 503。"""
    fake_llm = _FakeLLMClient(error=LLMConfigError("尚未配置有效的 LLM_API_KEY"))
    client = _make_client(tmp_path, fake_llm)
    try:
        batch_id = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        ).json()["batch_id"]
        resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert resp.status_code == 503
        assert "LLM_API_KEY" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_generate_report_upstream_error_returns_502(tmp_path: Path) -> None:
    """上游大模型超时/失败（LLMServiceError）时返回 502。"""
    fake_llm = _FakeLLMClient(error=LLMServiceError("调用大模型服务失败或超时"))
    client = _make_client(tmp_path, fake_llm)
    try:
        batch_id = client.post(
            "/api/v1/audit/upload",
            files={"file": ("clean.csv", _build_clean_csv_bytes(), "text/csv")},
        ).json()["batch_id"]
        resp = client.post(f"/api/v1/batches/{batch_id}/report")
        assert resp.status_code == 502
        assert "失败或超时" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_workpaper_excel_export_before_and_after_reconciliation(tmp_path: Path) -> None:
    """导出 4 页签 Excel 底稿（未对账 & 已对账两种状态）并核验内容。"""
    db_path = tmp_path / "workpaper.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "V501,2026-01-10,销售部,差旅住宿,携程商旅,1200.00,出差住宿",
                "V502,2026-01-10,销售部,差旅住宿,携程商旅,1200.00,重复报销",
                "V503,2026-01-12,行政部,办公用品,得力办公,350.00,无票补登文具",
            ]
        ).encode("utf-8-sig")
        up = client.post(
            "/api/v1/audit/upload",
            params={"enable_keyword_rules": "true"},
            files={"file": ("wp.csv", csv_bytes, "text/csv")},
        ).json()
        batch_id, alert_id = up["batch_id"], up["alerts"][0]["id"]

        client.patch(
            f"/api/v1/alerts/{alert_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "陈内审", "review_comment": "确认需追回重复款项"},
        )

        resp_no_recon = client.get(f"/api/v1/batches/{batch_id}/workpaper")
        assert resp_no_recon.status_code == 200
        wb1 = openpyxl.load_workbook(io.BytesIO(resp_no_recon.content))
        assert wb1.sheetnames == ["审计结论汇总", "风险告警及复核明细", "银企对账差异明细", "各部门费用汇总"]
        summary_values_1 = [row[1] for row in wb1["审计结论汇总"].iter_rows(min_row=2, values_only=True)]
        assert "未执行银企对账" in summary_values_1
        assert 2750.0 in summary_values_1

        bank_csv = "\n".join(
            [
                "bank_tx_id,tx_date,counterparty,amount,ref_voucher_id,memo",
                "B501,2026-01-10,携程商旅,1200.00,V501,正常付款",
                "B503,2026-01-12,得力办公,350.00,V503,正常付款",
                "B599,2026-01-20,未知私户,888.00,,疑似账外转款",
            ]
        ).encode("utf-8-sig")
        assert client.post(
            f"/api/v1/batches/{batch_id}/reconcile",
            files={"file": ("bank.csv", bank_csv, "text/csv")},
        ).status_code == 200

        wb2 = openpyxl.load_workbook(io.BytesIO(client.get(f"/api/v1/batches/{batch_id}/workpaper").content))
        statuses = {r[0] for r in wb2["银企对账差异明细"].iter_rows(min_row=2, values_only=True)}
        assert {"有账无银", "有银无账"}.issubset(statuses)
        assert "完全勾稽" not in statuses
    finally:
        app.dependency_overrides.clear()


def test_workpaper_nonexistent_batch_returns_404(tmp_path: Path) -> None:
    """请求不存在批次的 /workpaper 返回 404。"""
    db_path = tmp_path / "wp_404.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        assert client.get("/api/v1/batches/999999/workpaper").status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_rating_tier_mapping() -> None:
    """量化积分总体评级映射边界。"""
    assert map_overall_rating(0)[0] == "满意"
    assert map_overall_rating(6)[0] == "基本满意"
    assert map_overall_rating(10)[0] == "基本满意（存在例外）"
    assert map_overall_rating(23)[0] == "需改进"
    assert map_overall_rating(40)[0] == "不满意（重大缺陷）"


def test_split_consolidation_scoring_and_recon_finding() -> None:
    """split_approvals 与 split_approvals_window 合并计 1 次 Medium(3分)，银企差异生成 High(10分)。"""
    batch_info, summary, alerts, expenses, recon = _structured_ctx()
    report = build_structured_audit_report(batch_info, summary, alerts, expenses=expenses, reconciliation=recon)
    es = report["executive_summary"]
    findings = report["findings"]

    assert es["report_no"] == "LG-IA-2026-0021"
    assert es["clean_rate_pct"] == "98.5%"
    assert es["total_score"] == 23
    assert es["overall_rating"] == "需改进"
    assert es["rating_counts"] == {"critical": 0, "high": 2, "medium": 1, "low": 0}
    assert [f["finding_id"] for f in findings] == ["F-01", "F-02", "F-03"]
    assert findings[1]["category_key"] == "split_approvals"
    assert findings[1]["group_count"] == 2
    assert findings[2]["category_key"] == "bank_reconciliation"

    md = render_standard_audit_markdown(report)
    assert "干净行数" not in md
    assert "异常行数" not in md


def test_llm_json_slot_filling_and_fact_guardrail() -> None:
    """LLM 返回受控 JSON 短句时成功填入 Finding 槽位并通过事实核验。"""
    batch_info, summary, alerts, expenses, recon = _structured_ctx()
    fake = _SlotFakeLLM(
        {
            "management_summary": "本批次整体评级为需改进，去重风险敞口 ¥13,060.00。",
            "findings": [
                {
                    "finding_id": "F-01",
                    "title": "差旅住宿费用存在同日重复报销",
                    "cause": "审核环节缺少供应商归一化自动查重。",
                    "recommendation": "48 小时内追回重复支付款项并上线硬拦截。",
                }
            ],
        }
    )
    res = generate_batch_report(batch_info, summary, alerts, fake, expenses=expenses, reconciliation=recon)
    assert fake.call_count == 1
    assert res["verification"]["status"] == "PASSED"
    assert res["structured_report"]["findings"][0]["title"] == "差旅住宿费用存在同日重复报销"
    assert "差旅住宿费用存在同日重复报销" in res["report_markdown"]


def test_json_slot_correction_on_tampered_amount() -> None:
    """JSON 槽位初稿篡改金额时拦截并自动重试纠偏（CORRECTED）。"""

    class _RetryFakeLLM:
        def __init__(self) -> None:
            self.call_count = 0

        @property
        def model_name(self) -> str:
            return "retry-fake-llm"

        def generate_report(self, _sys: str, _usr: str) -> str:
            self.call_count += 1
            if self.call_count == 1:
                return json.dumps(
                    {
                        "management_summary": "初稿误写去重风险敞口 ¥99,999.00。",
                        "findings": [{"finding_id": "F-01", "title": "重复入账与报销"}],
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "management_summary": "本批次整体评级为需改进，去重风险敞口 ¥13,060.00。",
                    "findings": [{"finding_id": "F-01", "title": "重复入账与报销"}],
                },
                ensure_ascii=False,
            )

    batch_info, summary, alerts, expenses, recon = _structured_ctx()
    fake = _RetryFakeLLM()
    res = generate_batch_report(batch_info, summary, alerts, fake, expenses=expenses, reconciliation=recon)
    assert fake.call_count == 2
    assert res["verification"]["status"] == "CORRECTED"
    assert res["verification"]["attempts"] == 2
    assert "99,999.00" not in res["report_markdown"]


def test_no_banned_terms_in_user_facing_report_and_workpaper() -> None:
    """渲染报告与底稿模块不含禁用非审计词汇。"""
    batch_info, summary, alerts, expenses, recon = _structured_ctx()
    report = build_structured_audit_report(batch_info, summary, alerts, expenses=expenses, reconciliation=recon)
    md = render_standard_audit_markdown(report)
    for word in ("干净行数", "异常行数", "脏数据", "口径", "降噪", "护栏", "幻觉", "高危", "中危", "红旗", "尖峰"):
        assert word not in md, f"report_markdown 不应包含禁用词: {word}"

    root = Path(__file__).resolve().parent.parent
    for rel in ("src/workpaper.py", "src/audit_report_builder.py"):
        text = (root / rel).read_text(encoding="utf-8")
        for word in ("脏数据", "高危", "中危", "极危", "对手方", "合法报销"):
            assert word not in text, f"{rel} 不应包含禁用词: {word}"


def test_export_report_docx_endpoint() -> None:
    """POST /api/v1/reports/export-docx 返回有效 Word 文档且含核心内容。"""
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


def test_department_inquiry_isolation_and_formula_injection_guard(tmp_path: Path) -> None:
    """分部门导出严格隔离、反馈列留白及防 Excel 公式注入。"""
    db_path = tmp_path / "inquiry.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                'M001,2026-03-02,市场部,业务招待,尊享餐厅,1200.00,"=SUM(1,1)无票招待"',
                'M002,2026-03-02,市场部,业务招待,尊享餐厅,1200.00,"+HYPERLINK(1)无票招待"',
                "R001,2026-03-03,研发部,云服务,阿里云,2600.00,常规支出",
                "R002,2026-03-03,研发部,云服务,阿里云,2600.00,重复支出",
            ]
        ).encode("utf-8")

        up = client.post(
            "/api/v1/audit/upload?enable_keyword_rules=true",
            files={"file": ("inq.csv", csv_bytes, "text/csv")},
        )
        batch_id = up.json()["batch_id"]

        depts = client.get(f"/api/v1/batches/{batch_id}/inquiries/departments")
        assert {d["department"] for d in depts.json()["departments"]} == {"市场部", "研发部"}

        z_resp = client.get(f"/api/v1/batches/{batch_id}/inquiries/export")
        assert z_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(z_resp.content)) as zf:
            names = zf.namelist()
            assert len(names) == 2
            mkt_name = next(n for n in names if "市场部" in n)
            rd_name = next(n for n in names if "研发部" in n)

            wb_mkt = openpyxl.load_workbook(io.BytesIO(zf.read(mkt_name)))
            ws_mkt = wb_mkt.active
            mkt_all_text = "\n".join(
                str(cell.value or "") for row in ws_mkt.iter_rows(values_only=False) for cell in row
            )
            assert "M001" in mkt_all_text
            assert "R001" not in mkt_all_text and "研发部" not in mkt_all_text

            headers = [ws_mkt.cell(row=4, column=c).value for c in range(1, 16)]
            assert headers[-4:] == ["业务部门情况说明", "佐证材料编号", "预计补充日期", "部门负责人确认"]
            for c in range(12, 16):
                assert ws_mkt.cell(row=5, column=c).value in ("", None)

            notes = [str(ws_mkt.cell(row=r, column=8).value or "") for r in range(5, ws_mkt.max_row + 1)]
            assert any(n.startswith("'=SUM(1,1)") for n in notes)
            assert any(n.startswith("'+HYPERLINK(1)") for n in notes)

            wb_rd = openpyxl.load_workbook(io.BytesIO(zf.read(rd_name)))
            rd_all_text = "\n".join(
                str(cell.value or "") for row in wb_rd.active.iter_rows(values_only=False) for cell in row
            )
            assert "R001" in rd_all_text
            assert "M001" not in rd_all_text and "市场部" not in rd_all_text
    finally:
        app.dependency_overrides.clear()


def test_multiline_voucher_aggregation_across_all_backend_modules() -> None:
    """同一记账凭证号含 3 条分录时，跨 workpaper/reporter/builder/exporter 精确汇总不覆盖。"""
    expenses = [
        {
            "row_number": 2,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-05",
            "department": "销售部",
            "category": "办公用品",
            "vendor": "晨光文具",
            "amount": Decimal("1200.00"),
            "amount_cents": 120000,
            "note": "无票采购办公用品",
        },
        {
            "row_number": 3,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-07",
            "department": "市场部",
            "category": "业务招待费",
            "vendor": "翠园酒家",
            "amount": Decimal("3800.00"),
            "amount_cents": 380000,
            "note": "无票客户晚宴",
        },
        {
            "row_number": 4,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-05",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "华住酒店",
            "amount": Decimal("900.00"),
            "amount_cents": 90000,
            "note": "正常出差住宿",
        },
    ]
    alerts = [
        {
            "id": 1,
            "rule_name": "keyword_red_flags",
            "summary": "第 2 行含敏感词：无票",
            "review_status": "PENDING",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 2,
                "amount": "1200.00",
                "department": "销售部",
                "vendor": "晨光文具",
                "matched_keywords": ["无票"],
            },
        },
        {
            "id": 2,
            "rule_name": "keyword_red_flags",
            "summary": "第 3 行含敏感词：无票",
            "review_status": "PENDING",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 3,
                "amount": "3800.00",
                "department": "市场部",
                "vendor": "翠园酒家",
                "matched_keywords": ["无票"],
            },
        },
        {
            "id": 3,
            "rule_name": "timing_anomalies",
            "summary": "第 3 行周六非工作日入账",
            "review_status": "CONFIRMED",
            "details": {
                "voucher_id": "记-202603-001",
                "row_number": 3,
                "amount": "3800.00",
                "department": "市场部",
                "vendor": "翠园酒家",
            },
        },
    ]
    dept_summary = [
        {"department": "销售部", "expense_count": 2, "total_amount": Decimal("2100.00")},
        {"department": "市场部", "expense_count": 1, "total_amount": Decimal("3800.00")},
    ]

    assert _compute_dedup_risk_amount(alerts, expenses) == Decimal("5000.00")

    exec_sum = _build_executive_summary(dept_summary, alerts, expenses=expenses)
    assert exec_sum["legal_total_amount"] == "5900.00"
    assert exec_sum["dedup_risk_amount"] == "5000.00"
    assert {d["department"]: d["risk_amount"] for d in exec_sum["top_risk_departments"]} == {
        "市场部": "3800.00",
        "销售部": "1200.00",
    }

    structured = build_structured_audit_report(
        batch_info={"id": 1, "source_file": "multi.xlsx", "total_rows": 3, "clean_rows": 3, "dirty_rows": 0},
        summary=dept_summary,
        alerts=alerts,
        expenses=expenses,
    )
    assert structured["executive_summary"]["dedup_risk_amount"] == "5000.00"

    by_dept = _collect_rows_by_department(alerts, expenses)
    assert set(by_dept.keys()) == {"销售部", "市场部"}
    assert by_dept["销售部"][0]["amount"] == Decimal("1200.00")
    assert by_dept["市场部"][0]["amount"] == Decimal("3800.00")
    assert len(by_dept["市场部"][0]["concerns"]) == 2
    assert by_dept["市场部"][0]["review_status"] == "CONFIRMED"


def test_docx_evidence_table_renders_voucher_ids() -> None:
    """Word 报告证据表真实展示 voucher_ids（而非 '—'），并兼容单数 voucher_id。"""
    payload = {
        "batch_id": 7,
        "source_file": "q1_expenses.xlsx",
        "generated_at": "2026-03-20T10:00:00+00:00",
        "structured_report": {
            "executive_summary": {
                "report_no": "LG-IA-2026-0007",
                "overall_rating": "需改进",
                "total_score": 16,
                "legal_total_amount": "12000.00",
                "dedup_risk_amount": "2560.00",
            },
            "management_summary": "本次专项核查发现重复列支。",
            "findings": [
                {
                    "finding_id": "F-01",
                    "title": "重复入账与报销",
                    "rating": "High",
                    "score": 10,
                    "control_area": "费用审批",
                    "criteria": "严禁重复报销。",
                    "cause": "缺乏查重机制。",
                    "effect": "造成资金损失。",
                    "recommendation": "启用系统查重。",
                    "alert_ids": [1],
                    "observation_rows": [
                        {
                            "voucher_ids": ["V2026-0016", "V2026-0017"],
                            "date": "2026-03-10",
                            "vendor": "携程商旅",
                            "amount": "2560.00",
                        },
                        {
                            "voucher_id": "V2026-0099",
                            "date": "2026-03-11",
                            "vendor": "顺丰速运",
                            "amount": "320.00",
                        },
                    ],
                }
            ],
            "action_plan": [],
            "positive_observations": [],
            "scope_and_limitations": "仅基于导入数据。",
        },
    }
    doc = Document(io.BytesIO(build_audit_report_docx_bytes(payload)))
    ev_tbl = doc.tables[1]
    assert ev_tbl.rows[1].cells[0].text == "V2026-0016、V2026-0017"
    assert ev_tbl.rows[2].cells[0].text == "V2026-0099"


def test_generate_batch_report_merges_json_slots_and_restores_entities() -> None:
    """云端/本地模式必须下发 JSON 槽位指令、脱敏还原实体并合并回 structured_report。"""
    fake_llm = _SlotFakeLLM(
        {
            "management_summary": "本批次核查发现往来单位_01存在重复列支，例外事项金额 2560.00 元。",
            "findings": [
                {
                    "finding_id": "F-01",
                    "title": "重复列支费用（润色标题）",
                    "criteria": "严禁同一业务重复申请报销。",
                    "cause": "审批环节缺乏自动查重比对。",
                    "effect": "导致重复支付 2560.00 元。",
                    "recommendation": "启用系统级报销查重并追回重复付款。",
                }
            ],
        }
    )
    batch_info = {"id": 9, "source_file": "test.csv", "total_rows": 2, "clean_rows": 2, "dirty_rows": 0}
    summary = [{"department": "销售部", "expense_count": 2, "total_amount": "2560.00"}]
    alerts = [
        {
            "id": 1,
            "rule_name": "duplicate_claims",
            "summary": "2026-03-10 携程商旅 金额 1280.00 重复 2 次",
            "details": {
                "voucher_ids": ["V2026-0001", "V2026-0002"],
                "row_numbers": [2, 3],
                "fingerprint": {"vendor": "携程商旅", "amount": "1280.00", "department": "销售部"},
            },
        }
    ]
    expenses = [
        {
            "row_number": 2,
            "voucher_id": "V2026-0001",
            "expense_date": "2026-03-10",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "携程商旅",
            "amount": Decimal("1280.00"),
            "note": "机密客户拜访摘要",
        },
        {
            "row_number": 3,
            "voucher_id": "V2026-0002",
            "expense_date": "2026-03-10",
            "department": "销售部",
            "category": "差旅住宿",
            "vendor": "携程商旅",
            "amount": Decimal("1280.00"),
            "note": "机密客户拜访摘要",
        },
    ]

    result = generate_batch_report(
        batch_info=batch_info,
        summary=summary,
        alerts=alerts,
        llm_client=fake_llm,
        expenses=expenses,
        report_mode="cloud_masked",
    )
    assert "JSON" in fake_llm.last_system_prompt
    assert "structured_findings_summary" in fake_llm.last_user_prompt
    assert "携程商旅" not in fake_llm.last_user_prompt
    assert "机密客户拜访摘要" not in fake_llm.last_user_prompt
    assert "携程商旅" in result["structured_report"]["management_summary"]
    assert result["structured_report"]["findings"][0]["title"] == "重复列支费用（润色标题）"
    assert result["verification"]["status"] == "PASSED"
