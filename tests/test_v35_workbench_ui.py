"""v3.5 邮箱式白盒审计工作台重构离线自动化测试（pytest）。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from frontend.metrics import (
    build_voucher_investigation_queue,
    group_consolidated_reconciliation,
    is_low_amount_denoised_candidate,
)
from frontend.styles import render_consolidated_group_card


def _make_expense(vid: str, amt: str, dt: str = "2026-01-12", note: str = "常规报销", row: int = 2) -> dict:
    return {
        "row_number": row,
        "voucher_id": vid,
        "expense_date": dt,
        "department": "市场部",
        "category": "团队餐饮",
        "vendor": "星河餐饮",
        "amount": amt,
        "note": note,
    }


def test_investigation_queue_multi_signal_and_recon_scoring() -> None:
    """场景 1：双规则叠加 > 单规则；叠加银企 BOOK_ONLY/AMOUNT_MISMATCH 再 +20 且封顶 100。"""
    expenses = [
        _make_expense("V-CRIT", "2000.00", row=2),
        _make_expense("V-MID", "1500.00", row=3),
        _make_expense("V-SINGLE", "900.00", row=4),
    ]
    alerts = [
        {"id": 1, "rule_name": "duplicate_claims", "summary": "dup", "details": {"voucher_ids": ["V-CRIT", "V-SINGLE"]}},
        {"id": 2, "rule_name": "keyword_red_flags", "summary": "kw", "details": {"voucher_id": "V-CRIT"}},
        {"id": 3, "rule_name": "amount_outliers", "summary": "out", "details": {"voucher_id": "V-MID"}},
    ]
    reconciliation = {
        "items": [
            {"voucher_id": "V-CRIT", "match_status": "BOOK_ONLY"},
            {"voucher_id": "V-MID", "match_status": "AMOUNT_MISMATCH"},
            {"voucher_id": "V-SINGLE", "match_status": "MATCHED"},
        ]
    }

    queue = build_voucher_investigation_queue(expenses, alerts, reconciliation=reconciliation)
    by_vid = {item["voucher_id"]: item for item in queue}

    assert queue[0]["voucher_id"] == "V-CRIT"
    assert by_vid["V-CRIT"]["risk_score"] == 100  # 45+40+15+20 封顶 100
    assert by_vid["V-CRIT"]["risk_level"] == "CRITICAL"
    assert by_vid["V-MID"]["risk_score"] == 50    # 30+20
    assert by_vid["V-MID"]["risk_level"] == "HIGH"
    assert by_vid["V-SINGLE"]["risk_score"] == 45  # 仅重复报销，完全勾稽不加分


def test_investigation_queue_whitebox_explain_tags() -> None:
    """场景 2：准确提取实体归一化变体与 log_iqr 阈值白盒可解释标签。"""
    expenses = [_make_expense("V-WB", "28600.00", row=2)]
    alerts = [
        {
            "id": 10,
            "rule_name": "duplicate_claims",
            "summary": "实体归一化查重",
            "details": {
                "voucher_ids": ["V-WB"],
                "vendors_involved": ["星河商旅", "星河旅行网（上海）有限公司"],
                "canonical_vendor": "星河",
            },
        },
        {
            "id": 11,
            "rule_name": "amount_outliers",
            "summary": "大额尖峰",
            "details": {
                "voucher_id": "V-WB",
                "method": "log_iqr",
                "upper_bound": "4120.50",
            },
        },
    ]

    queue = build_voucher_investigation_queue(expenses, alerts)
    tags = queue[0]["explain_tags"]
    assert any("实体归一化" in t and "星河" in t for t in tags)
    assert any("对数 IQR 阈值" in t and "4,120.50" in t for t in tags)


def test_group_consolidated_reconciliation_only_n_to_1() -> None:
    """场景 3：准确识别 3 笔报销共享同一 bank_tx_id 的合并组，不混入普通 1 对 1 记录。"""
    recon_items = [
        {"match_status": "MATCHED", "bank_tx_id": "BNK-GRP", "tx_date": "2026-01-12", "counterparty": "得力办公", "voucher_id": "V1", "expense_date": "2026-01-10", "book_amount": "120.00", "bank_amount": "120.00"},
        {"match_status": "MATCHED", "bank_tx_id": "BNK-GRP", "tx_date": "2026-01-12", "counterparty": "得力办公", "voucher_id": "V2", "expense_date": "2026-01-11", "book_amount": "180.00", "bank_amount": "180.00"},
        {"match_status": "MATCHED", "bank_tx_id": "BNK-GRP", "tx_date": "2026-01-12", "counterparty": "得力办公", "voucher_id": "V3", "expense_date": "2026-01-11", "book_amount": "200.00", "bank_amount": "198.00"},
        {"match_status": "MATCHED", "bank_tx_id": "BNK-ONE", "tx_date": "2026-01-15", "counterparty": "顺丰速运", "voucher_id": "V4", "expense_date": "2026-01-15", "book_amount": "80.00", "bank_amount": "80.00"},
        {"match_status": "BOOK_ONLY", "bank_tx_id": None, "voucher_id": "V5", "book_amount": "90.00", "bank_amount": "0.00"},
    ]

    groups = group_consolidated_reconciliation(recon_items)
    assert len(groups) == 1
    assert groups[0]["bank_tx_id"] == "BNK-GRP"
    assert groups[0]["bundle_size"] == 3
    assert groups[0]["total_book_amount"] == Decimal("500.00")
    assert groups[0]["total_bank_amount"] == Decimal("498.00")
    assert groups[0]["total_diff_amount"] == Decimal("2.00")


def test_consolidated_group_card_xss_escaped() -> None:
    """场景 4：N 对 1 合并付款流向卡片全量 html.escape() 防 XSS。"""
    evil = "<script>alert(1)</script>"
    html_out = render_consolidated_group_card(
        {
            "bank_tx_id": evil,
            "tx_date": "2026-01-12",
            "counterparty": evil,
            "bundle_size": 2,
            "total_bank_amount": Decimal("500.00"),
            "total_diff_amount": Decimal("0.00"),
            "expenses": [{"voucher_id": evil, "expense_date": "2026-01-10", "book_amount": Decimal("250.00")}],
        }
    )
    assert "<script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out


def test_denoised_candidate_no_hardcoded_note_keywords() -> None:
    """场景 5：is_low_amount_denoised_candidate 不再依赖硬编码“低额/噪音”文本。"""
    weekday_with_fake_note = _make_expense("V-WK", "100.00", dt="2026-01-12", note="低额噪音演示")
    assert is_low_amount_denoised_candidate(weekday_with_fake_note, Decimal("500"), True) is False

    weekend_small = _make_expense("V-END", "120.00", dt="2026-01-17", note="普通加班打车")
    assert is_low_amount_denoised_candidate(weekend_small, Decimal("500"), True) is True


def test_v35_architecture_guard_and_single_risk_score_def() -> None:
    """场景 6：frontend/ 零 import src；src/rules.py 中 compute_voucher_risk_scores 仅定义 1 次。"""
    root = Path(__file__).resolve().parent.parent
    for py_file in (root / "frontend").rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "import src" not in content, f"{py_file} 违反前后端分离红线"
        assert "from src" not in content, f"{py_file} 违反前后端分离红线"

    rules_src = (root / "src" / "rules.py").read_text(encoding="utf-8")
    assert rules_src.count("def compute_voucher_risk_scores") == 1
    assert rules_src.count("_RULE_BASE_WEIGHTS:") == 1
