"""“地狱级混乱格式” 10,000 行全链路极限压力测试（直连 http://127.0.0.1:8000）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BASE_URL = "http://127.0.0.1:8000"
CHAOS_XLSX = ROOT / "data" / "chaos_expenses_10k.xlsx"
CHAOS_BANK_TSV = ROOT / "data" / "chaos_bank_10k.tsv"
CHAOS_HTML_XLS = ROOT / "data" / "chaos_expenses_html_disguised.xls"


def _timed(label: str, fn):
    t0 = time.perf_counter()
    resp = fn()
    dt_ms = (time.perf_counter() - t0) * 1000.0
    size_kb = len(resp.content) / 1024.0
    print(f"[{resp.status_code}] {label:<46} | {dt_ms:8.1f} ms | {size_kb:8.1f} KB")
    return resp, dt_ms, size_kb


def main() -> None:
    xlsx_bytes = CHAOS_XLSX.read_bytes()
    tsv_bytes = CHAOS_BANK_TSV.read_bytes()
    html_xls_bytes = CHAOS_HTML_XLS.read_bytes()

    with httpx.Client(base_url=BASE_URL, timeout=180.0) as client:
        # 1. HTML 伪装 .xls 万能探测
        r_html, _, _ = _timed(
            "1. inspect HTML-disguised .xls (200 rows)",
            lambda: client.post(
                "/api/v1/ingest/inspect?file_kind=expense",
                files={"file": (CHAOS_HTML_XLS.name, html_xls_bytes, "application/vnd.ms-excel")},
            ),
        )
        assert r_html.status_code == 200, r_html.text[:300]
        h_info = r_html.json()
        print(
            f"   -> detected_format={h_info['detected_format']}, "
            f"header_row_idx={h_info['header_row_index']}, headers={h_info['headers']}"
        )

        # 2. 多 Sheet + 合并单元格 + 装饰抬头 + 借贷分列 + 合计行 XLSX 探测
        r_insp, _, _ = _timed(
            "2. inspect CHAOS 10k .xlsx",
            lambda: client.post(
                "/api/v1/ingest/inspect?file_kind=expense",
                files={
                    "file": (
                        CHAOS_XLSX.name,
                        xlsx_bytes,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            ),
        )
        assert r_insp.status_code == 200, r_insp.text[:300]
        info = r_insp.json()
        flat_map = {k: v["source_col"] for k, v in info["mapping_suggestions"].items() if v["source_col"]}
        print(
            f"   -> format={info['detected_format']}, sheet={info['selected_sheet']}, "
            f"header_row={info['header_row_index'] + 1}, recon={info['table_reconciliation']}"
        )
        print(f"   -> auto_mapping={flat_map}")

        # 3. 万能导入提交（10,000 行混乱 XLSX + 红字冲销 + 全部规则）
        r_commit, _, _ = _timed(
            "3. POST /ingest/commit CHAOS 10k .xlsx",
            lambda: client.post(
                "/api/v1/ingest/commit",
                data={
                    "sheet_name": info["selected_sheet"],
                    "header_row_index": str(info["header_row_index"]),
                    "column_mapping_json": json.dumps(flat_map, ensure_ascii=False),
                    "split_window_days": "3",
                    "split_threshold": "5000",
                    "materiality_threshold": "500",
                    "enable_timing_rules": "true",
                    "exempt_travel_weekend": "true",
                    "enable_keyword_rules": "true",
                    "allow_reversals": "true",
                    "enable_fuzzy_vendor": "true",
                    "duplicate_date_tolerance": "1",
                    "outlier_method": "log_iqr",
                    "min_group_size": "10",
                    "enable_near_threshold": "true",
                },
                files={
                    "file": (
                        CHAOS_XLSX.name,
                        xlsx_bytes,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            ),
        )
        assert r_commit.status_code == 200, r_commit.text[:400]
        cdata = r_commit.json()
        batch_id = cdata["batch_id"]
        print(
            f"   -> batch_id={batch_id}, total={cdata['total_rows']}, clean={cdata['clean_rows']}, "
            f"dirty={cdata['dirty_rows']}, alerts={cdata['alert_count']}, "
            f"reversal_pairs={len(cdata['reversal_pairs'])}, "
            f"unmatched_reversals={len(cdata['unmatched_reversals'])}"
        )
        print(f"   -> table_reconciliation={cdata['table_reconciliation']}")

        # 4. GB18030 制表符 .tsv 混乱银行对账单核对（10k x 10k）
        r_rec, _, _ = _timed(
            f"4. POST /batches/{batch_id}/reconcile (GB18030 .tsv)",
            lambda: client.post(
                f"/api/v1/batches/{batch_id}/reconcile"
                "?date_tolerance_days=3&enable_consolidated_matching=true"
                "&fee_tolerance_yuan=5.00&enable_fuzzy_counterparty=true",
                files={"file": (CHAOS_BANK_TSV.name, tsv_bytes, "text/tab-separated-values")},
            ),
        )
        if r_rec.status_code == 200:
            rs = r_rec.json()["summary"]
            print(
                f"   -> recon: match_rate={rs['match_rate']:.2f}%, balanced={rs['is_balanced']}, "
                f"matched={rs['matched_count']}, consolidated={rs['consolidated_group_count']}, "
                f"fee_adj={rs['fee_adjusted_count']}, mismatch={rs['mismatch_count']}, "
                f"book_only={rs['book_only_count']}, bank_only={rs['bank_only_count']}, "
                f"dirty_bank={rs['dirty_bank_rows']}"
            )
        else:
            print(f"   -> RECON FAILED: {r_rec.status_code} {r_rec.text[:400]}")

        # 5. 底稿 + 问询单 + 离线报告 + Word 导出
        _timed(f"5. GET /batches/{batch_id}/workpaper (.xlsx)", lambda: client.get(f"/api/v1/batches/{batch_id}/workpaper"))
        _timed(f"6. GET /batches/{batch_id}/inquiries/export (.zip)", lambda: client.get(f"/api/v1/batches/{batch_id}/inquiries/export"))
        r_rep, _, _ = _timed(
            f"7. POST /batches/{batch_id}/report (offline)",
            lambda: client.post(f"/api/v1/batches/{batch_id}/report?report_mode=offline"),
        )
        assert r_rep.status_code == 200
        _timed("8. POST /reports/export-docx (.docx)", lambda: client.post("/api/v1/reports/export-docx", json=r_rep.json()))

        print(json.dumps({"chaos_batch_id": batch_id}))


if __name__ == "__main__":
    main()
