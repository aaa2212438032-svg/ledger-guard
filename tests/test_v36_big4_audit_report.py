"""v3.6 四大（PwC / KPMG）标准内部审计报告改造离线自动化测试（pytest）。"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from frontend.styles import render_big4_executive_strip, render_big4_finding_card
from src.audit_report_builder import (
    build_structured_audit_report,
    map_overall_rating,
    render_standard_audit_markdown,
)
from src.reporter import generate_batch_report


class SlotFakeLLM:
    """返回受控 JSON 短句槽位的假大模型客户端。"""

    def __init__(self, payload: dict) -> None:
        self._text = json.dumps(payload, ensure_ascii=False)
        self.call_count = 0

    @property
    def model_name(self) -> str:
        return "slot-fake-llm"

    def generate_report(self, _system_prompt: str, _user_prompt: str) -> str:
        self.call_count += 1
        return self._text


def _ctx():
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


def test_rating_tier_mapping() -> None:
    """场景 1：PwC 风格积分总体评级映射边界。"""
    assert map_overall_rating(0)[0] == "满意"
    assert map_overall_rating(6)[0] == "基本满意"
    assert map_overall_rating(10)[0] == "基本满意（存在例外）"
    assert map_overall_rating(23)[0] == "需改进"
    assert map_overall_rating(40)[0] == "不满意（重大缺陷）"


def test_split_consolidation_scoring_and_recon_finding() -> None:
    """场景 2：split_approvals 与 split_approvals_window 合并计 1 次 Medium(3分)，银企差异生成 High(10分)。"""
    batch_info, summary, alerts, expenses, recon = _ctx()
    report = build_structured_audit_report(batch_info, summary, alerts, expenses=expenses, reconciliation=recon)
    es = report["executive_summary"]
    findings = report["findings"]

    assert es["report_no"] == "LG-IA-2026-0021"
    assert es["clean_rate_pct"] == "98.5%"
    # duplicate_claims(High 10) + split_approvals(Medium 3) + bank_reconciliation(High 10) = 23
    assert es["total_score"] == 23
    assert es["overall_rating"] == "需改进"
    assert es["rating_counts"] == {"critical": 0, "high": 2, "medium": 1, "low": 0}
    assert [f["finding_id"] for f in findings] == ["F-01", "F-02", "F-03"]
    assert findings[1]["category_key"] == "split_approvals"
    assert findings[1]["group_count"] == 2  # 同日 + 跨日合并为 1 项 Finding
    assert findings[2]["category_key"] == "bank_reconciliation"

    md = render_standard_audit_markdown(report)
    assert "干净行数" not in md
    assert "异常行数" not in md
    assert "LG-IA-2026-0021" not in md  # 页眉元数据不重复堆砌


def test_llm_json_slot_filling_and_fact_guardrail() -> None:
    """场景 3：LLM 返回受控 JSON 短句时成功填入 Finding 槽位并通过事实核验。"""
    batch_info, summary, alerts, expenses, recon = _ctx()
    fake = SlotFakeLLM(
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


def test_big4_html_renderers_xss_and_no_4space_indent() -> None:
    """场景 4：四大报告 HTML 渲染器全量 html.escape() 防 XSS 且无 4 空格前导缩进。"""
    evil = '<script>alert("xss")</script>'
    strip_html = render_big4_executive_strip(
        {
            "executive_summary": {
                "overall_rating": evil,
                "overall_rating_en": evil,
                "total_score": 13,
                "rating_counts": {"critical": 0, "high": 1, "medium": 1, "low": 0},
                "legal_total_amount": "30000.00",
                "dedup_risk_amount": "13060.00",
                "risk_exposure_ratio": "43.5%",
            }
        }
    )
    card_html = render_big4_finding_card(
        {
            "finding_id": "F-01",
            "title": evil,
            "rating": "High",
            "score": 10,
            "control_area": evil,
            "group_count": 2,
            "voucher_count": 4,
            "sample_ratio_pct": "2.0%",
            "total_finding_amount": "2560.00",
            "criteria": evil,
            "cause": evil,
            "effect": evil,
            "recommendation": evil,
            "owner": evil,
            "due_date": "2 个工作日内",
        }
    )
    for out in (strip_html, card_html):
        assert "<script>" not in out
        assert "&lt;script&gt;" in out
        assert all(not line.startswith("    ") for line in out.splitlines())

    # 架构红线守卫
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    for py_file in frontend_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content
        assert "from src" not in content


def test_json_slot_correction_on_tampered_amount() -> None:
    """场景 5：JSON 槽位初稿篡改金额时拦截并自动重试纠偏（CORRECTED）。"""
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

    batch_info, summary, alerts, expenses, recon = _ctx()
    fake = _RetryFakeLLM()
    res = generate_batch_report(batch_info, summary, alerts, fake, expenses=expenses, reconciliation=recon)
    assert fake.call_count == 2
    assert res["verification"]["status"] == "CORRECTED"
    assert res["verification"]["attempts"] == 2
    assert "99,999.00" not in res["report_markdown"]


def test_no_banned_terms_in_user_facing_report_and_ui() -> None:
    """场景 6：验证渲染报告与前端核心文件不含禁用非审计词汇。"""
    batch_info, summary, alerts, expenses, recon = _ctx()
    report = build_structured_audit_report(batch_info, summary, alerts, expenses=expenses, reconciliation=recon)
    md = render_standard_audit_markdown(report)
    banned_report = ["干净行数", "异常行数", "脏数据", "口径", "降噪", "护栏", "幻觉", "高危", "中危", "红旗", "尖峰"]
    for word in banned_report:
        assert word not in md, f"report_markdown 不应包含禁用词: {word}"

    root = Path(__file__).resolve().parent.parent
    for rel in ("frontend/app.py", "src/workpaper.py", "src/audit_report_builder.py"):
        text = (root / rel).read_text(encoding="utf-8")
        for word in ("脏数据", "高危", "中危", "极危", "对手方", "合法报销"):
            assert word not in text, f"{rel} 不应包含禁用词: {word}"
