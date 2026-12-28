"""10,000 行账务 + 银行对账单全链路 API 压力测试脚本（直连本地 http://127.0.0.1:8000）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "http://127.0.0.1:8000"
EXPENSE_CSV = ROOT / "data" / "stress_expenses_10k.csv"
BANK_CSV = ROOT / "data" / "stress_bank_10k.csv"


def _timed(label: str, fn):
    t0 = time.perf_counter()
    resp = fn()
    dt_ms = (time.perf_counter() - t0) * 1000.0
    size_kb = len(resp.content) / 1024.0
    print(f"[{resp.status_code}] {label:<42} | {dt_ms:8.1f} ms | {size_kb:8.1f} KB")
    return resp, dt_ms, size_kb


def main() -> None:
    exp_bytes = EXPENSE_CSV.read_bytes()
    bank_bytes = BANK_CSV.read_bytes()

    with httpx.Client(base_url=BASE_URL, timeout=180.0) as client:
        # 1. 万能导入探测预览（10,000 行）
        r_insp, _, _ = _timed(
            "1. POST /api/v1/ingest/inspect (10k)",
            lambda: client.post(
                "/api/v1/ingest/inspect?file_kind=expense",
                files={"file": (EXPENSE_CSV.name, exp_bytes, "text/csv")},
            ),
        )
        assert r_insp.status_code == 200, r_insp.text[:300]

        # 2. 全量上传 + 清洗 + 红字冲销 + 6 条审计规则 + SQLite 落库
        r_up, _, _ = _timed(
            "2. POST /api/v1/audit/upload (10k + all rules)",
            lambda: client.post(
                "/api/v1/audit/upload"
                "?split_window_days=3&split_threshold=5000&materiality_threshold=500"
                "&enable_timing_rules=true&exempt_travel_weekend=true"
                "&enable_keyword_rules=true&allow_reversals=true"
                "&enable_fuzzy_vendor=true&duplicate_date_tolerance=1"
                "&outlier_method=log_iqr&min_group_size=10&enable_near_threshold=true",
                files={"file": (EXPENSE_CSV.name, exp_bytes, "text/csv")},
            ),
        )
        assert r_up.status_code == 200, r_up.text[:300]
        up_data = r_up.json()
        batch_id = up_data["batch_id"]
        print(
            f"   -> batch_id={batch_id}, clean_rows={up_data['clean_rows']}, "
            f"dirty_rows={up_data['dirty_rows']}, alerts={up_data['alert_count']}, "
            f"reversal_pairs={len(up_data['reversal_pairs'])}"
        )

        # 3. 拉取 10,000 行明细账 JSON
        r_exp, _, _ = _timed(
            f"3. GET /batches/{batch_id}/expenses (10k rows)",
            lambda: client.get(f"/api/v1/batches/{batch_id}/expenses"),
        )
        assert r_exp.status_code == 200

        # 4. 拉取告警列表（含 vendor_history 跨批次扫描）
        r_al, _, _ = _timed(
            f"4. GET /batches/{batch_id}/alerts (+history)",
            lambda: client.get(f"/api/v1/batches/{batch_id}/alerts"),
        )
        assert r_al.status_code == 200

        # 5. 部门汇总 & 元数据
        _timed(
            f"5. GET /batches/{batch_id}/summary",
            lambda: client.get(f"/api/v1/batches/{batch_id}/summary"),
        )
        _timed(
            f"6. GET /batches/{batch_id}/metadata",
            lambda: client.get(f"/api/v1/batches/{batch_id}/metadata"),
        )

        # 6. 10,000 行账务 × ~9,900 行银行流水银企对账（含 N 对 1 合并付款 + 手续费容限 + 单位归并）
        r_rec, _, _ = _timed(
            f"7. POST /batches/{batch_id}/reconcile (10k x 10k)",
            lambda: client.post(
                f"/api/v1/batches/{batch_id}/reconcile"
                "?date_tolerance_days=3&enable_consolidated_matching=true"
                "&fee_tolerance_yuan=5.00&enable_fuzzy_counterparty=true",
                files={"file": (BANK_CSV.name, bank_bytes, "text/csv")},
            ),
        )
        assert r_rec.status_code == 200, r_rec.text[:300]
        rs = r_rec.json()["summary"]
        print(
            f"   -> recon: match_rate={rs['match_rate']:.2f}%, balanced={rs['is_balanced']}, "
            f"matched={rs['matched_count']}, consolidated_groups={rs['consolidated_group_count']}, "
            f"fee_adj={rs['fee_adjusted_count']}, mismatch={rs['mismatch_count']}, "
            f"book_only={rs['book_only_count']}, bank_only={rs['bank_only_count']}, "
            f"items_returned={len(r_rec.json()['items'])}"
        )

        # 7. 读取已落库银企对账全量明细
        _timed(
            f"8. GET /batches/{batch_id}/reconciliation",
            lambda: client.get(f"/api/v1/batches/{batch_id}/reconciliation"),
        )

        # 8. 导出 4 页签 Excel 审计底稿
        _timed(
            f"9. GET /batches/{batch_id}/workpaper (.xlsx)",
            lambda: client.get(f"/api/v1/batches/{batch_id}/workpaper"),
        )

        # 9. 导出分部门隔离《审计问询单》(.zip)
        _timed(
            f"10. GET /batches/{batch_id}/inquiries/export (.zip)",
            lambda: client.get(f"/api/v1/batches/{batch_id}/inquiries/export"),
        )

        # 10. 纯离线出具专项内部审计报告 + 导出 Word (.docx)
        r_rep, _, _ = _timed(
            f"11. POST /batches/{batch_id}/report (offline)",
            lambda: client.post(f"/api/v1/batches/{batch_id}/report?report_mode=offline"),
        )
        assert r_rep.status_code == 200, r_rep.text[:300]
        _timed(
            "12. POST /reports/export-docx (.docx)",
            lambda: client.post("/api/v1/reports/export-docx", json=r_rep.json()),
        )

        print(json.dumps({"stress_batch_id": batch_id}))


if __name__ == "__main__":
    main()
