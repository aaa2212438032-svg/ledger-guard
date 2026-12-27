"""v4.2 测试：批次元数据与报告持久化、原地重审、批次级联删除。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.api import app, get_db_path, get_llm_client


class _DummyLLMClient:
    model_name = "mock-v42"

    def __init__(self) -> None:
        self.calls = 0

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        self.calls += 1
        return json.dumps(
            {
                "management_summary": "本批次已完成审计核查。",
                "finding_narratives": {},
                "positive_observations": ["核心费用类别明细完整。"],
                "scope_and_limitations": "仅针对本次导入流水开展程序核查。",
            },
            ensure_ascii=False,
        )


def _sample_csv_bytes() -> bytes:
    lines = [
        "voucher_id,expense_date,department,category,vendor,amount,note",
        "V001,2026-03-02,研发部,云服务,阿里云,1200.00,常规支出",
        "V002,2026-03-02,研发部,云服务,阿里云,1200.00,常规支出",
        "V003,2026-03-03,市场部,差旅费,携程商旅,3200.00,客户拜访",
        "V004,2026-03-04,市场部,差旅费,携程商旅,2400.00,客户拜访",
        "V005,2026-03-05,行政部,办公用品,京东,abc,非法金额行",
    ]
    return "\n".join(lines).encode("utf-8")


def test_v42_metadata_report_reaudit_and_delete(tmp_path: Path):
    db_path = tmp_path / "v42_test.db"
    fake_llm = _DummyLLMClient()
    app.dependency_overrides[get_db_path] = lambda: db_path
    app.dependency_overrides[get_llm_client] = lambda: fake_llm
    try:
        client = TestClient(app)

        # 1. 上传含 1 条剔除行 + 重复/拆单的测试 CSV
        up = client.post(
            "/api/v1/audit/upload?split_window_days=3&split_threshold=5000",
            files={"file": ("v42_sample.csv", _sample_csv_bytes(), "text/csv")},
        )
        assert up.status_code == 200, up.text
        batch_id = up.json()["batch_id"]
        assert up.json()["dirty_rows"] == 1

        # 2. 元数据持久化可独立读取
        meta = client.get(f"/api/v1/batches/{batch_id}/metadata")
        assert meta.status_code == 200
        meta_data = meta.json()
        assert len(meta_data["dirty_records"]) == 1
        assert meta_data["dirty_records"][0]["voucher_id"] == "V005"
        assert meta_data["audit_params"]["split_window_days"] == 3

        # 3. 尚未生成报告时 GET /report 返回 404
        assert client.get(f"/api/v1/batches/{batch_id}/report").status_code == 404

        # 4. 生成报告并持久化，再次 GET 不触发 LLM 调用
        gen = client.post(f"/api/v1/batches/{batch_id}/report")
        assert gen.status_code == 200, gen.text
        calls_after_gen = fake_llm.calls
        assert calls_after_gen >= 1

        saved_rep = client.get(f"/api/v1/batches/{batch_id}/report")
        assert saved_rep.status_code == 200
        assert saved_rep.json()["batch_id"] == batch_id
        assert fake_llm.calls == calls_after_gen

        # 5. 原地按新参数重跑审计：提高审批线到 10000，拆单告警应消失，且旧报告被清空
        reaudit = client.post(
            f"/api/v1/batches/{batch_id}/reaudit",
            json={
                "split_window_days": 3,
                "split_threshold": "10000",
                "materiality_threshold": "500",
                "enable_timing_rules": False,
                "enable_keyword_rules": False,
                "enable_fuzzy_vendor": True,
                "duplicate_date_tolerance": 1,
                "outlier_method": "log_iqr",
                "min_group_size": 5,
                "exempt_travel_weekend": False,
            },
        )
        assert reaudit.status_code == 200, reaudit.text
        rule_names = {a["rule_name"] for a in reaudit.json()["alerts"]}
        assert "split_approvals_window" not in rule_names
        assert client.get(f"/api/v1/batches/{batch_id}/report").status_code == 404

        # 6. 删除批次：外键级联清理成功，再次删除返回 404
        deleted = client.delete(f"/api/v1/batches/{batch_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "batch_id": batch_id}
        assert client.delete(f"/api/v1/batches/{batch_id}").status_code == 404
        assert client.get(f"/api/v1/batches/{batch_id}/metadata").status_code == 404
    finally:
        app.dependency_overrides.clear()
