"""LedgerGuard v4.3 企业内审 P0 实战闭环全离线自动化测试（全部使用 tmp_path）。"""

from __future__ import annotations

import io
import json
import zipfile
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from src.api import app, get_db_path, get_llm_client
from src.privacy import AuditSanitizer
from src.rules import detect_near_threshold_approvals


class _CapturingFakeLLM:
    """捕获外发给大模型的所有 Prompt，用于验证三层脱敏防泄密。"""

    model_name = "mock-enterprise-llm"

    def __init__(self, reply_text: str | None = None) -> None:
        self.calls = 0
        self.captured_system_prompts: list[str] = []
        self.captured_user_prompts: list[str] = []
        self._reply_text = reply_text

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        self.captured_system_prompts.append(system_prompt)
        self.captured_user_prompts.append(user_prompt)
        if self._reply_text is not None:
            return self._reply_text
        return json.dumps(
            {
                "management_summary": "部门_01 与 往来单位_01 涉及异常凭证需重点核查。",
                "findings": {},
                "positive_observations": ["其余费用类别样本完整。"],
                "scope_and_limitations": "仅针对本次导入流水范围开展核查。",
            },
            ensure_ascii=False,
        )


def test_sanitizer_prefix_collision_and_roundtrip() -> None:
    """任务 1.1：验证往来单位_1 与 往来单位_10 同前缀还原绝不串位。"""
    sanitizer = AuditSanitizer(strip_raw_notes=True)
    sanitizer.register_custom_mapping("往来单位_1", "甲科技股份有限公司")
    sanitizer.register_custom_mapping("往来单位_10", "乙咨询集团有限公司")
    sanitizer.register_custom_mapping("部门_1", "市场部")
    sanitizer.register_custom_mapping("部门_10", "资金管理部")

    masked_text = "部门_10 向 往来单位_10 付款，另 部门_1 向 往来单位_1 付款。"
    restored = sanitizer.restore_text(masked_text)

    assert restored == "资金管理部 向 乙咨询集团有限公司 付款，另 市场部 向 甲科技股份有限公司 付款。"
    assert "往来单位_" not in restored
    assert "部门_" not in restored
    assert sanitizer.find_unresolved_tokens(restored) == []


def test_cloud_masked_strips_real_entities_and_raw_notes_and_offline_docx(
    tmp_path: Path, monkeypatch
) -> None:
    """任务 1.2 & 1.3：外发 JSON 严禁出现真实单位名/部门名/原始摘要；无 Key 离线模式零网络出 Word。"""
    db_path = tmp_path / "v43_privacy.db"
    fake_llm = _CapturingFakeLLM()
    app.dependency_overrides[get_db_path] = lambda: db_path
    app.dependency_overrides[get_llm_client] = lambda: fake_llm

    secret_vendor = "星辰绝密供应链有限公司"
    secret_dept = "战略投资核心部"
    secret_note = "无票绝密内部回扣备忘录XYZ999"

    csv_bytes = "\n".join(
        [
            "voucher_id,expense_date,department,category,vendor,amount,note",
            f"V901,2026-03-02,{secret_dept},咨询服务,{secret_vendor},1880.00,{secret_note}",
            f"V902,2026-03-02,{secret_dept},咨询服务,{secret_vendor},1880.00,{secret_note}",
        ]
    ).encode("utf-8")

    try:
        client = TestClient(app)
        up = client.post(
            "/api/v1/audit/upload?enable_keyword_rules=true",
            files={"file": ("secret.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200, up.text
        batch_id = up.json()["batch_id"]

        # 1) 已脱敏云端模式：捕获外发请求体并断言零泄密
        rep = client.post(f"/api/v1/batches/{batch_id}/report?report_mode=cloud_masked")
        assert rep.status_code == 200, rep.text
        body = rep.json()
        assert fake_llm.calls == 1
        outbound_prompt = fake_llm.captured_user_prompts[0]
        assert secret_vendor not in outbound_prompt
        assert secret_dept not in outbound_prompt
        assert secret_note not in outbound_prompt
        assert "往来单位_01" in outbound_prompt
        assert "部门_01" in outbound_prompt

        # 返回结果中已无损还原回真实企业名称，并回报模式与脱敏实体数
        assert body["report_mode_used"] == "cloud_masked"
        assert body["sanitized_entities_count"] >= 2
        assert secret_vendor in body["report_markdown"] or secret_dept in body["report_markdown"]

        # 2) 纯离线标准模板模式：零 LLM 调用，且可完整导出有效 .docx
        calls_before_offline = fake_llm.calls
        off_rep = client.post(f"/api/v1/batches/{batch_id}/report?report_mode=offline")
        assert off_rep.status_code == 200, off_rep.text
        off_body = off_rep.json()
        assert fake_llm.calls == calls_before_offline
        assert off_body["report_mode_used"] == "offline"
        assert off_body["structured_report"] is not None
        assert len(off_body["report_markdown"]) > 40

        docx_resp = client.post("/api/v1/reports/export-docx", json=off_body)
        assert docx_resp.status_code == 200
        assert docx_resp.content[:2] == b"PK"  # 标准 .docx ZIP 魔数

        # 3) capabilities 接口绝不泄露任何密钥
        monkeypatch.setenv("LLM_API_KEY", "sk-super-secret-never-leak-12345")
        caps = client.get("/api/v1/reports/capabilities")
        assert caps.status_code == 200
        assert "sk-super-secret" not in caps.text
        assert caps.json()["offline_available"] is True
        assert caps.json()["cloud_masked_available"] is True
    finally:
        app.dependency_overrides.clear()

    # 4) 无 LLM_API_KEY 且使用默认 client 时，auto 模式自动降级走 offline，零外网请求
    monkeypatch.setenv("LLM_API_KEY", "")
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client_default = TestClient(app)
        auto_off = client_default.post(f"/api/v1/batches/{batch_id}/report?report_mode=auto")
        assert auto_off.status_code == 200, auto_off.text
        assert auto_off.json()["report_mode_used"] == "offline"
    finally:
        app.dependency_overrides.clear()


def test_near_threshold_frequency_guard_and_category_override() -> None:
    """任务 2.1：卡线区间单笔不触发，同组 >=2 笔中风险、>=3 笔高风险，支持分科目阈值覆盖。"""
    records = [
        # 办公用品专属审批线 2000 -> 卡线区间 [1800, 2000)
        # 行政部仅 1 笔（单笔偶发，严禁误报）
        {
            "voucher_id": "NT01",
            "row_number": 2,
            "expense_date": "2026-03-01",
            "department": "行政部",
            "category": "办公用品",
            "vendor": "得力办公",
            "amount": Decimal("1950.00"),
            "note": "正常采买",
        },
        # 研发部 2 笔 -> 中风险
        {
            "voucher_id": "NT02",
            "row_number": 3,
            "expense_date": "2026-03-02",
            "department": "研发部",
            "category": "办公用品",
            "vendor": "晨光文具",
            "amount": Decimal("1850.00"),
            "note": "采买1",
        },
        {
            "voucher_id": "NT03",
            "row_number": 4,
            "expense_date": "2026-03-05",
            "department": "研发部",
            "category": "办公用品",
            "vendor": "晨光文具",
            "amount": Decimal("1980.00"),
            "note": "采买2",
        },
        # 市场部使用默认 5000 审批线 -> 卡线区间 [4500, 5000)，连续 3 笔 -> 高风险
        {
            "voucher_id": "NT04",
            "row_number": 5,
            "expense_date": "2026-03-02",
            "department": "市场部",
            "category": "业务招待",
            "vendor": "金鼎酒楼",
            "amount": Decimal("4600.00"),
            "note": "招待1",
        },
        {
            "voucher_id": "NT05",
            "row_number": 6,
            "expense_date": "2026-03-06",
            "department": "市场部",
            "category": "业务招待",
            "vendor": "金鼎酒楼",
            "amount": Decimal("4880.00"),
            "note": "招待2",
        },
        {
            "voucher_id": "NT06",
            "row_number": 7,
            "expense_date": "2026-03-10",
            "department": "市场部",
            "category": "业务招待",
            "vendor": "金鼎酒楼",
            "amount": Decimal("4990.00"),
            "note": "招待3",
        },
    ]

    alerts = detect_near_threshold_approvals(
        records,
        default_threshold=Decimal("5000"),
        category_thresholds={"办公用品": Decimal("2000")},
        min_count=2,
    )
    assert len(alerts) == 2

    by_dept = {a["department"]: a for a in alerts}
    assert "行政部" not in by_dept  # 单笔不误报
    assert by_dept["研发部"]["risk_level"] == "中风险"
    assert by_dept["研发部"]["threshold"] == Decimal("2000")
    assert by_dept["研发部"]["voucher_ids"] == ["NT02", "NT03"]

    assert by_dept["市场部"]["risk_level"] == "高风险"
    assert by_dept["市场部"]["threshold"] == Decimal("5000")
    assert by_dept["市场部"]["voucher_ids"] == ["NT04", "NT05", "NT06"]


def test_rules_crud_whitelist_custom_keywords_and_rerun(tmp_path: Path) -> None:
    """任务 2.2：白名单保留在明细账与总体金额中且豁免疑点；自定义敏感词命中并写入依据；支持重算。"""
    db_path = tmp_path / "v43_rules.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        # 1) 配置分科目审批线 + 长期白名单 + 自定义敏感词
        r_cat = client.put(
            "/api/v1/rules/category-thresholds",
            json={"category": "办公用品", "threshold": "2000"},
        )
        assert r_cat.status_code == 200
        assert r_cat.json()["threshold_cents"] == 200000

        r_wl = client.post(
            "/api/v1/rules/whitelist",
            json={"vendor_name": "国网电力物业有限公司", "reason": "月度水电固定缴费", "added_by": "王审计"},
        )
        assert r_wl.status_code == 200

        r_kw = client.post(
            "/api/v1/rules/keywords",
            json={"keyword": "返点协调", "risk_level": "高风险", "note": "销售返点排查"},
        )
        assert r_kw.status_code == 200

        # 2) 上传测试表：含白名单重复金额（应豁免疑点但保留在总账）+ 自定义敏感词 + 分科目拆单
        csv_bytes = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "W001,2026-03-02,行政部,物业水电,国网电力物业有限公司,3000.00,电费1",
                "W002,2026-03-02,行政部,物业水电,国网电力物业有限公司,3000.00,电费2",
                "K001,2026-03-03,销售部,市场推广,星河会展,1500.00,渠道返点协调费用",
                "S001,2026-03-04,研发部,办公用品,得力办公,1200.00,耗材1",
                "S002,2026-03-04,研发部,办公用品,得力办公,1100.00,耗材2",
            ]
        ).encode("utf-8")

        up = client.post(
            "/api/v1/audit/upload?enable_keyword_rules=true&enable_near_threshold=true",
            files={"file": ("policy.csv", csv_bytes, "text/csv")},
        )
        assert up.status_code == 200, up.text
        up_data = up.json()
        batch_id = up_data["batch_id"]
        assert up_data["whitelist_exempt_count"] == 2

        # 验证白名单单位仍完整计入明细账与审计总体金额（总计 9800.00）
        exp_resp = client.get(f"/api/v1/batches/{batch_id}/expenses")
        assert exp_resp.json()["expense_count"] == 5
        sum_resp = client.get(f"/api/v1/batches/{batch_id}/summary")
        assert sum_resp.json()["whitelist_exempt_count"] == 2
        total_cents = sum(d["total_amount_cents"] for d in sum_resp.json()["departments"])
        assert total_cents == 980000

        # 验证白名单不触发重复报销，但自定义敏感词和分科目拆单（2000元）准确命中
        alerts = up_data["alerts"]
        all_flagged_vouchers = set()
        for a in alerts:
            d = a["details"]
            if d.get("voucher_id"):
                all_flagged_vouchers.add(d["voucher_id"])
            for v in d.get("voucher_ids") or []:
                all_flagged_vouchers.add(v)
        assert "W001" not in all_flagged_vouchers
        assert "W002" not in all_flagged_vouchers
        assert "K001" in all_flagged_vouchers
        assert "S001" in all_flagged_vouchers and "S002" in all_flagged_vouchers

        kw_alert = next(a for a in alerts if a["rule_name"] == "keyword_red_flags")
        assert "返点协调" in kw_alert["summary"]
        assert "自定义敏感词" in kw_alert["summary"]

        # 3) 移除白名单后调用 rerun-rules，白名单单位立刻被检出
        wl_id = r_wl.json()["id"]
        assert client.delete(f"/api/v1/rules/whitelist/{wl_id}").status_code == 200
        rerun = client.post(f"/api/v1/batches/{batch_id}/rerun-rules")
        assert rerun.status_code == 200, rerun.text
        assert rerun.json()["whitelist_exempt_count"] == 0
        assert any(a["rule_name"] == "duplicate_claims" for a in rerun.json()["alerts"])
    finally:
        app.dependency_overrides.clear()


def test_department_inquiry_isolation_and_formula_injection_guard(tmp_path: Path) -> None:
    """任务 3：分部门导出严格隔离（部门 A 绝对不含部门 B 数据）、反馈列留白、防 Excel 公式注入。"""
    db_path = tmp_path / "v43_inquiry.db"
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
        assert up.status_code == 200
        batch_id = up.json()["batch_id"]

        depts = client.get(f"/api/v1/batches/{batch_id}/inquiries/departments")
        assert depts.status_code == 200
        dept_names = {d["department"] for d in depts.json()["departments"]}
        assert dept_names == {"市场部", "研发部"}

        # 导出全部门 .zip 并逐个工作簿校验严格数据隔离 + 反馈列空白 + 防公式注入
        z_resp = client.get(f"/api/v1/batches/{batch_id}/inquiries/export")
        assert z_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(z_resp.content)) as zf:
            names = zf.namelist()
            assert len(names) == 2
            mkt_name = next(n for n in names if "市场部" in n)
            rd_name = next(n for n in names if "研发部" in n)

            wb_mkt = load_workbook(io.BytesIO(zf.read(mkt_name)))
            ws_mkt = wb_mkt.active
            mkt_all_text = "\n".join(
                str(cell.value or "")
                for row in ws_mkt.iter_rows(values_only=False)
                for cell in row
            )
            assert "M001" in mkt_all_text
            assert "R001" not in mkt_all_text
            assert "研发部" not in mkt_all_text
            assert "阿里云" not in mkt_all_text

            # 检查表头反馈列与数据行反馈列空白
            headers = [ws_mkt.cell(row=4, column=c).value for c in range(1, 16)]
            assert headers[-4:] == ["业务部门情况说明", "佐证材料编号", "预计补充日期", "部门负责人确认"]
            for c in range(12, 16):
                assert ws_mkt.cell(row=5, column=c).value in ("", None)

            # 防公式注入校验：摘要列（第 8 列）以 = 或 + 开头必须已加单引号前缀
            notes = [str(ws_mkt.cell(row=r, column=8).value or "") for r in range(5, ws_mkt.max_row + 1)]
            assert any(n.startswith("'=SUM(1,1)") for n in notes)
            assert any(n.startswith("'+HYPERLINK(1)") for n in notes)

            wb_rd = load_workbook(io.BytesIO(zf.read(rd_name)))
            ws_rd = wb_rd.active
            rd_all_text = "\n".join(
                str(cell.value or "")
                for row in ws_rd.iter_rows(values_only=False)
                for cell in row
            )
            assert "R001" in rd_all_text
            assert "M001" not in rd_all_text
            assert "市场部" not in rd_all_text
            assert "尊享餐厅" not in rd_all_text
    finally:
        app.dependency_overrides.clear()


def test_append_only_review_logs_and_cross_batch_vendor_history(tmp_path: Path) -> None:
    """任务 4：连续复核严格追加多条不可变 review_logs；跨批次历史计数准确排除当前批次自身。"""
    db_path = tmp_path / "v43_logs_hist.db"
    app.dependency_overrides[get_db_path] = lambda: db_path
    try:
        client = TestClient(app)

        # 批次 1：携程商旅 出现重复报销并被确认为发现
        csv1 = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "B1-01,2026-01-10,销售部,差旅费,携程商旅,1280.00,出差1",
                "B1-02,2026-01-10,销售部,差旅费,携程商旅,1280.00,出差2",
            ]
        ).encode("utf-8")
        b1 = client.post("/api/v1/audit/upload", files={"file": ("b1.csv", csv1, "text/csv")}).json()
        b1_id = b1["batch_id"]
        alert1_id = b1["alerts"][0]["id"]

        # 连续两次修改复核状态：PENDING -> CONFIRMED -> FALSE_POSITIVE -> CONFIRMED
        p1 = client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "初核确认重复"},
        )
        assert p1.status_code == 200
        p2 = client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "FALSE_POSITIVE", "reviewer": "张复核", "review_comment": "暂存争议"},
        )
        assert p2.status_code == 200
        p3 = client.patch(
            f"/api/v1/alerts/{alert1_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "陈经理", "review_comment": "复核终审确认发现"},
        )
        assert p3.status_code == 200

        logs_resp = client.get(f"/api/v1/alerts/{alert1_id}/logs")
        assert logs_resp.status_code == 200
        logs = logs_resp.json()["logs"]
        assert len(logs) == 3
        assert [(l["old_status"], l["new_status"], l["reviewer"]) for l in logs] == [
            ("PENDING", "CONFIRMED", "李审计"),
            ("CONFIRMED", "FALSE_POSITIVE", "张复核"),
            ("FALSE_POSITIVE", "CONFIRMED", "陈经理"),
        ]

        # 批次 2：携程旅行网（上海）有限公司（同实体变体）再次出现异常，且也在批次 2 自身被确认
        csv2 = "\n".join(
            [
                "voucher_id,expense_date,department,category,vendor,amount,note",
                "B2-01,2026-02-12,销售部,差旅费,携程旅行网（上海）有限公司,1560.00,出差A",
                "B2-02,2026-02-12,销售部,差旅费,携程旅行网（上海）有限公司,1560.00,出差B",
            ]
        ).encode("utf-8")
        b2 = client.post("/api/v1/audit/upload", files={"file": ("b2.csv", csv2, "text/csv")}).json()
        b2_id = b2["batch_id"]
        alert2_id = b2["alerts"][0]["id"]
        client.patch(
            f"/api/v1/alerts/{alert2_id}/review",
            json={"review_status": "CONFIRMED", "reviewer": "李审计", "review_comment": "再次确认重复"},
        )

        # 查询批次 2 视角下的历史计数：必须仅计批次 1（1 次 / 1 个批次），严禁把批次 2 自身算进去
        hist_b2 = client.get(
            f"/api/v1/vendors/history?vendor_name=携程旅行网（上海）有限公司&exclude_batch_id={b2_id}"
        )
        assert hist_b2.status_code == 200
        hdata = hist_b2.json()
        assert hdata["prior_confirmed_count"] == 1
        assert hdata["prior_batch_count"] == 1
        assert hdata["latest_batch_id"] == b1_id

        # 批次 2 告警列表应同步附带该 vendor_history
        b2_alerts = client.get(f"/api/v1/batches/{b2_id}/alerts").json()["alerts"]
        assert b2_alerts[0]["vendor_history"]["prior_confirmed_count"] == 1
        assert b2_alerts[0]["vendor_history"]["prior_batch_count"] == 1
    finally:
        app.dependency_overrides.clear()


def test_detect_header_row_skips_horizontal_merged_banner() -> None:
    """回归测试：横向合并说明行展开后文字完全重复，绝不能被误判为真表头行。"""
    from src.universal_ingest import detect_header_row

    banner = ["说明：含部门、科目及合并单元格"] * 8
    rows = [
        ["XX集团 2026年度费用明细表"] * 8,
        [""] * 8,
        banner,
        ["凭证字号", "业务日期", "成本中心", "科目名称", "收款方全称", "借方发生额", "贷方发生额", "报销事由"],
        ["记-001", "2026-03-02", "研发部", "云服务", "阿里云", "1280.00", "", "常规支出"],
    ]
    assert detect_header_row(rows, file_kind="expense") == 3

