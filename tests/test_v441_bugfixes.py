"""v4.4.1 缺陷清零与稳定性收口全离线回归测试套件。

覆盖 6 项核心修复：
1. CORS preflight OPTIONS 放行 PUT 方法；
2. Word (.docx) 报告证据表真实渲染 voucher_ids（非 '—'）；
3. reaudit / rerun-rules 保留红字冲销对冲与缺列导入降级状态（不复活误报）；
4. 银企对账第 1 轮一证多行整证核销且 SUM(bank) == B.amount_cents 与 is_balanced == True；
5. 同时开启 fee_tolerance_yuan=5.00 与 enable_tax_rate_matching=True 时，¥100 vs ¥103 优先命中增值税 3% 匹配；
6. generate_batch_report 在云端/本地模式下发受控 JSON 槽位指令、合并回 structured_report 并完成脱敏还原与事实核验。
"""

from __future__ import annotations

import io
import json
from decimal import Decimal
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient

from src.api import app, get_db_path
from src.reconciler import reconcile_ledger_and_bank
from src.report_docx import build_audit_report_docx_bytes
from src.reporter import generate_batch_report
from src.storage import init_db


def _make_client(tmp_path: Path) -> TestClient:
    db_path = tmp_path / "v441_test.db"
    init_db(db_path)
    app.dependency_overrides[get_db_path] = lambda: db_path
    return TestClient(app)


def test_cors_preflight_allows_put_for_category_thresholds(tmp_path: Path) -> None:
    """OPTIONS 预检请求必须放行 PUT 方法，确保 Vite 开发态保存分科目审批线不被拦截。"""
    client = _make_client(tmp_path)
    try:
        resp = client.options(
            "/api/v1/rules/category-thresholds",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert resp.status_code == 200
        allow_methods = resp.headers.get("access-control-allow-methods", "")
        assert "PUT" in [m.strip().upper() for m in allow_methods.split(",")]
    finally:
        app.dependency_overrides.clear()


def test_docx_evidence_table_renders_voucher_ids() -> None:
    """导出的 Word 报告证据表必须真实展示 voucher_ids（而非全为空 '—'），并兼容单数 voucher_id。"""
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
    raw_bytes = build_audit_report_docx_bytes(payload)
    doc = Document(io.BytesIO(raw_bytes))
    # 第 0 张表是元数据表，第 1 张表是证据明细表
    ev_tbl = doc.tables[1]
    assert ev_tbl.rows[1].cells[0].text == "V2026-0016、V2026-0017"
    assert ev_tbl.rows[2].cells[0].text == "V2026-0099"


def test_reaudit_and_rerun_preserve_reversals_and_missing_columns(tmp_path: Path) -> None:
    """重跑审计时：1）已红字冲销配对的原单不得复活；2）缺列导入不得产生假告警。"""
    client = _make_client(tmp_path)
    try:
        # 场景 A：标准上传含一笔原单 + 一笔同金额红字冲销（应该 0 条重复/关键词误报）
        rev_csv = (
            "voucher_id,expense_date,department,category,vendor,amount,note\n"
            "V-R1,2026-03-02,销售部,办公用品,晨光文具,1200.00,无票暂估采购\n"
            "V-R2,2026-03-03,销售部,办公用品,晨光文具,-1200.00,冲销错误单据\n"
            "V-OK,2026-03-04,销售部,办公用品,晨光文具,800.00,正常办公采购\n"
        ).encode("utf-8-sig")
        up = client.post(
            "/api/v1/audit/upload?allow_reversals=true&enable_keyword_rules=true",
            files={"file": ("rev.csv", rev_csv, "text/csv")},
        )
        assert up.status_code == 200
        up_body = up.json()
        assert len(up_body["reversal_pairs"]) == 1
        assert up_body["alert_count"] == 0
        rev_batch_id = up_body["batch_id"]

        # 原地 reaudit 与 rerun-rules 后，已对冲原单 V-R1（含"无票"）绝不能复活
        re_resp = client.post(
            f"/api/v1/batches/{rev_batch_id}/reaudit",
            json={
                "split_window_days": 3,
                "materiality_threshold": "0",
                "enable_timing_rules": True,
                "enable_keyword_rules": True,
                "enable_fuzzy_vendor": True,
                "duplicate_date_tolerance": 1,
                "outlier_method": "log_iqr",
                "min_group_size": 5,
                "split_threshold": "5000",
                "exempt_travel_weekend": False,
                "enable_near_threshold": True,
                "near_threshold_min_count": 2,
            },
        )
        assert re_resp.status_code == 200
        assert re_resp.json()["alert_count"] == 0

        rerun_resp = client.post(f"/api/v1/batches/{rev_batch_id}/rerun-rules")
        assert rerun_resp.status_code == 200
        assert rerun_resp.json()["alert_count"] == 0

        # 场景 B：万能导入缺少 vendor / expense_date / note 列
        minimal_csv = (
            "单号,部门,费用金额\n"
            "M-1,研发部,3000.00\n"
            "M-2,研发部,3000.00\n"
        ).encode("utf-8-sig")
        commit_resp = client.post(
            "/api/v1/ingest/commit",
            files={"file": ("minimal.csv", minimal_csv, "text/csv")},
            data={
                "sheet_name": "Sheet1",
                "header_row_index": "0",
                "column_mapping_json": json.dumps(
                    {"voucher_id": "单号", "department": "部门", "amount": "费用金额"},
                    ensure_ascii=False,
                ),
                "enable_timing_rules": "true",
                "enable_keyword_rules": "true",
                "materiality_threshold": "0",
            },
        )
        assert commit_resp.status_code == 200
        min_body = commit_resp.json()
        min_batch_id = min_body["batch_id"]
        # 缺 vendor/date 时不应产生重复报销或非工作日假告警
        assert min_body["alert_count"] == 0

        meta_before = client.get(f"/api/v1/batches/{min_batch_id}/metadata").json()
        assert meta_before["audit_params"]["has_vendor"] is False
        assert meta_before["audit_params"]["has_date"] is False
        assert meta_before["audit_params"]["has_note"] is False

        rerun_min = client.post(f"/api/v1/batches/{min_batch_id}/rerun-rules")
        assert rerun_min.status_code == 200
        assert rerun_min.json()["alert_count"] == 0
        meta_after = client.get(f"/api/v1/batches/{min_batch_id}/metadata").json()
        assert meta_after["audit_params"]["has_vendor"] is False
        assert meta_after["audit_params"]["has_date"] is False
        assert meta_after["audit_params"]["has_note"] is False
    finally:
        app.dependency_overrides.clear()


def test_reconciler_round1_whole_voucher_multiline_match() -> None:
    """一证多行分录在银行侧按整张凭证合计一次付款时，第 1 轮必须整证核销且双边平衡。"""
    expenses = [
        {
            "id": 1,
            "row_number": 2,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-10",
            "department": "研发部",
            "vendor": "阿里云计算",
            "amount": Decimal("1000.00"),
            "amount_cents": 100000,
        },
        {
            "id": 2,
            "row_number": 3,
            "voucher_id": "记-202603-001",
            "expense_date": "2026-03-10",
            "department": "研发部",
            "vendor": "阿里云计算",
            "amount": Decimal("2000.00"),
            "amount_cents": 200000,
        },
    ]
    bank_txs = [
        {
            "id": 10,
            "row_number": 2,
            "bank_tx_id": "BK-WHOLE-1",
            "tx_date": "2026-03-10",
            "counterparty": "阿里云计算",
            "amount": Decimal("3000.00"),
            "amount_cents": 300000,
            "ref_voucher_id": "记-202603-001",
        }
    ]
    res = reconcile_ledger_and_bank(expenses, bank_txs)
    assert res["summary"]["is_balanced"] is True
    assert res["summary"]["matched_count"] == 2
    assert res["summary"]["mismatch_count"] == 0
    assert res["summary"]["book_only_count"] == 0
    assert res["summary"]["bank_only_count"] == 0
    assert sum(it["bank_amount_cents"] for it in res["items"]) == 300000
    assert all("整证核销" in it["match_note"] for it in res["items"])


def test_vat_3pct_takes_priority_over_fee_tolerance() -> None:
    """¥100.00 账面 vs ¥103.00 银行实付且同时开启 5 元手续费容差与税率匹配时，必须优先识别为 3% 增值税。"""
    expenses = [
        {
            "id": 1,
            "row_number": 2,
            "voucher_id": "V-3PCT",
            "expense_date": "2026-03-10",
            "department": "行政部",
            "vendor": "打印中心",
            "amount": Decimal("100.00"),
            "amount_cents": 10000,
        }
    ]
    bank_txs = [
        {
            "id": 10,
            "row_number": 2,
            "bank_tx_id": "BK-3PCT",
            "tx_date": "2026-03-11",
            "counterparty": "打印中心",
            "amount": Decimal("103.00"),
            "amount_cents": 10300,
            "ref_voucher_id": "",
        }
    ]
    res = reconcile_ledger_and_bank(
        expenses,
        bank_txs,
        date_tolerance_days=3,
        fee_tolerance_cents=500,
        enable_tax_rate_matching=True,
    )
    assert res["summary"]["is_balanced"] is True
    assert res["summary"]["matched_count"] == 1
    assert res["summary"]["tax_adjusted_count"] == 1
    assert res["summary"]["fee_adjusted_count"] == 0
    assert "增值税 3%" in res["items"][0]["match_note"]


class _JsonSlotFakeLLM:
    model_name = "fake-json-slot-model"

    def __init__(self) -> None:
        self.last_system_prompt = ""
        self.last_user_prompt = ""

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.last_system_prompt = system_prompt
        self.last_user_prompt = user_prompt
        return json.dumps(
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
            },
            ensure_ascii=False,
        )


def test_generate_batch_report_merges_json_slots_and_restores_entities() -> None:
    """云端/本地模式必须下发 JSON 槽位指令、脱敏还原实体并合并回 structured_report。"""
    fake_llm = _JsonSlotFakeLLM()
    batch_info = {
        "id": 9,
        "source_file": "test.csv",
        "total_rows": 2,
        "clean_rows": 2,
        "dirty_rows": 0,
    }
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
    # 确认下发的是 JSON 槽位指令且外发内容不含真实往来单位与原始摘要
    assert "JSON" in fake_llm.last_system_prompt
    assert "structured_findings_summary" in fake_llm.last_user_prompt
    assert "携程商旅" not in fake_llm.last_user_prompt
    assert "机密客户拜访摘要" not in fake_llm.last_user_prompt

    # 确认已无损还原并合并进 structured_report，且事实核验通过
    assert "携程商旅" in result["structured_report"]["management_summary"]
    assert result["structured_report"]["findings"][0]["title"] == "重复列支费用（润色标题）"
    assert result["verification"]["status"] == "PASSED"
