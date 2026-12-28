<div align="center">

# LedgerGuard

**Deterministic-First Internal Audit & Bank Reconciliation Workbench (CAATs)**

English | [简体中文](README_ZH.md)

[![CI](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/Release-v5.0.0-0057FF)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![React 18 + TypeScript](https://img.shields.io/badge/React%2018%20%2B%20TypeScript-Vite%206-0057FF?logo=react&logoColor=white)
![Offline Tests](https://img.shields.io/badge/Offline%20Tests-113%20Passed-059669)
![Docker](https://img.shields.io/badge/Docker-Multi--Stage-2496ED?logo=docker&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)

</div>

---

**LedgerGuard** is a full-stack Computer-Assisted Audit Tools (CAATs) workbench built for corporate internal audit teams. It ingests messy real-world accounting spreadsheets, runs deterministic anti-fraud rules, executes multi-round bank-to-book reconciliation (including VAT tax-inclusive matching, N-to-1 consolidated payments, and 1-to-N split payments), tracks immutable human review trails, and exports isolated department inquiry sheets, 4-tab Excel audit workpapers, and formal Word (`.docx`) audit reports — **working 100% offline with zero LLM API key required**.

<p align="center">
  <img src="docs/assets/demo.gif" alt="LedgerGuard Interactive Workbench Walkthrough" width="100%" />
</p>

<details>
<summary><b>Static High-Res Screenshots (Overview · Investigation · Bank Reconciliation · Audit Report)</b></summary>
<br />

| Audit Overview Dashboard | Investigation & Review Workbench |
| :---: | :---: |
| <img src="docs/assets/overview.png" alt="LedgerGuard Audit Overview Dashboard" width="100%" /> | <img src="docs/assets/review.png" alt="Split-pane Alert Investigation Workbench" width="100%" /> |

| Multi-Round Bank Reconciliation | Structured Internal Audit Report |
| :---: | :---: |
| <img src="docs/assets/reconciliation.png" alt="Bank-to-Book Reconciliation" width="100%" /> | <img src="docs/assets/report.png" alt="Structured Internal Audit Report" width="100%" /> |

</details>

---

## Why LedgerGuard? (3 Core Engineering Pillars)

Most AI-finance demos dump raw CSVs into an LLM prompt and hope the model doesn't hallucinate arithmetic or leak sensitive corporate data. LedgerGuard is engineered on the opposite principle: **deterministic code owns 100% of math, accounting truth, and evidence; optional LLMs only polish constrained narrative slots behind strict privacy and verification gates.**

### 1. Anti-Hallucination & Privacy-First AI Report Pipeline
- **Zero-Key Offline Default**: Works completely offline out of the box using deterministic structured audit templates (`src/audit_report_builder.py` + `src/reporter.py`). Also supports local private models (Ollama / vLLM via `LOCAL_LLM_BASE_URL`).
- **3-Tier Outbound Sanitization (`src/privacy.py`)**: Before any payload leaves the host in cloud-assisted mode, `AuditSanitizer` masks every vendor, department, and person into numbered aliases (`往来单位_01`, `部门_01`…), **blocks raw free-text ledger memos (`strip_raw_notes=True`)**, and restores aliases by descending token length to prevent prefix collisions (`_1` vs `_10`).
- **Deterministic Post-Generation Fact Verifier (`src/fact_verifier.py`)**: Extracts every cited voucher ID, source row number, and currency figure (`Decimal`) from generated output against an exact payload whitelist in **< 1 ms**, automatically triggering a targeted correction retry on mismatch (**10 / 10 adversarial hallucination interception, 0 / 2 false blocks**).

### 2. Zero-Float Accounting Truth & Multi-Round Bank Reconciliation
- **Exact Integer-Cent Ledger (`Decimal` + `INTEGER` cents)**: Floating-point arithmetic is banned across ingestion, SQLite storage, SQL aggregation, reconciliation, and workpaper generation.
- **Multi-Line Accounting Vouchers & Red-Ink Reversals**: Indexes entries by `(voucher_id, row_number)` so ERP multi-line vouchers never overwrite each other; automatically nets 1-to-1 red-ink reversals before rule scanning while keeping trial balances intact.
- **5-Round Bank Reconciliation Engine (`src/reconciler.py`)**:
  1. **Round 1 — Voucher Reference Match**: Direct `ref_voucher_id` + bank memo regex voucher extraction + whole-voucher multi-line aggregation.
  2. **Round 2 — 1-to-1 Fuzzy Counterparty Match**: Normalized counterparty name + settlement date tolerance.
  3. **Round 3 — VAT Tax-Inclusive Match (Priority over Fee Tolerance)**: Recognizes standard Chinese VAT rates (`1% / 3% / 6% / 9% / 13%`) within ±1 cent rounding tolerance (e.g., ¥100.00 net book vs ¥103.00 tax-inclusive bank payout).
  4. **Round 3.5 — Small Bank Fee Tolerance**: Absorbs configurable cross-bank transfer fee variances (e.g., ≤ ¥5.00) while flagging real errors.
  5. **Round 4 & 4.5 — Pruned Subset-Sum DFS (`N-to-1` & `1-to-N`)**: Matches consolidated cashier payments (N vouchers → 1 bank transfer) and split installment payments (1 voucher → N bank transfers) with suffix-sum pruning and strict trial-balance verification (`is_balanced = True` to the exact cent).

### 3. Chaos-Hardened Universal Ingestion & Audit Governance
- **Universal Tabular Parser (`src/universal_ingest.py`)**: Magic-byte format detection for multi-sheet `.xlsx`, legacy binary `.xls`, OA/bank HTML-disguised `.xls`, and GB18030 `.csv`/`.tsv` (including unclosed double quotes); unmerges cells, skips decorative horizontal banners, forward-fills unmerged ERP continuation lines, strips invisible Unicode `Cf` characters (`\u200b`, `\ufeff`), validates real calendar dates (`2026-02-30` quarantined), parses accounting parentheses `(1,280.00)` and debit/credit split columns, reconciles against original subtotal/YTD rows, and saves reusable header mapping templates.
- **Audit-Grade Governance (`src/storage.py`, `src/exporter.py`)**: SQLite **WAL concurrency mode** (`PRAGMA foreign_keys = ON`), idempotent non-destructive schema migrations, soft batch archiving with restore box, append-only `review_logs` & `batch_audit_logs`, cross-batch vendor risk history, and department-isolated inquiry exports (`.xlsx` / `.zip`) with Excel formula-injection (`=`, `+`, `-`, `@`) neutralization.

---

## System Architecture

```mermaid
flowchart LR
    WEB["React 18 + TypeScript SPA\n(web/ · Vite Split Chunks + Paginated Views)"] -- "REST API" --> API["FastAPI App Entry\n(src/api.py + src/deps.py)"]
    API --> ROUTERS["6 Domain Routers\n(system · ingest · batches · reconcile · reports · rules_config)"]
    ROUTERS --> INGEST["Universal Ingest & Cleaner\n(universal_ingest.py · cleaner.py)"]
    INGEST --> RULES["Deterministic Audit Rules\n(rules.py · normalizer.py · rule_registry.py)"]
    ROUTERS --> RECON["Multi-Round Bank Reconciler\n(reconciler.py · VAT · Fee · N:1 & 1:N DFS)"]
    RULES --> DB["SQLite WAL Storage\n(storage.py · Integer Cents · Soft Archive · Append-Only Logs)"]
    RECON --> DB
    DB --> EXPORT["Deliverables & Workpapers\n(workpaper.py · exporter.py · report_docx.py)"]
    DB --> REPORT["Structured Report & Guardrail\n(audit_report_builder.py · privacy.py · fact_verifier.py)"]
    EXPORT -- ".xlsx / .zip / .docx" --> WEB
    REPORT -- "Offline / Masked LLM + Fact Verification" --> WEB
```

---

## Quantitative Benchmarks & Chaos Stress Testing

### 1. Reproducible Ground-Truth Benchmark (`seed=42`, 1,000+ transactions)

Run `python -m benchmarks.evaluate` to reproduce the exact metrics below ([full report](benchmarks/reports/v34_full_summary.md)):

| Evaluation Dimension | Baseline (v2.0) F1 | Current F1 | Gain | FP / FN Reduction |
| :--- | ---: | ---: | ---: | :---: |
| **Overall Single-Ledger Audit (Voucher-Level)** | 72.3% | **98.3%** | **+26.0 pp** | FP `17 → 1` · FN `16 → 1` |
| Rule 1: Duplicate Claims (Union-Find Vendor Normalization) | 63.2% | **100.0%** | **+36.8 pp** | FN `14 → 0` |
| Rule 2: Same/Cross-Day Split Approvals | 55.6% | **94.1%** | **+38.6 pp** | FP `9 → 1` · FN `7 → 1` |
| Rule 3: Amount Outliers (`IQR → log_iqr` + Small-Sample Guard) | 41.4% | **100.0%** | **+58.6 pp** | FP `17 → 0` |
| **Bank Reconciliation Variance Detection (N:1 + Fee Tolerance)** | 50.0% | **100.0%** | **+50.0 pp** | FP `38 → 0` |
| **Post-Generation Fact Verifier (Adversarial Hallucination Suite)** | — | **10 / 10 (100%)** | `0.96 ms` | **0 / 2** benign false blocks |

### 2. 15,000 & 30,000-Row Chaos Stress Verification
Tested against synthetic multi-sheet ERP exports combining hidden sheets, 12-row decorative banners, merged cells, unmerged continuation lines, `\u200b` zero-width characters, invalid dates (`2026-02-30`), GB18030 HTML-disguised `.xls`, unclosed quotes in `.tsv`, and 10-thread concurrent SQLite WAL read/write pressure:
- **0 unhandled exceptions** across full ingest → audit → bank reconciliation → Excel/Word/ZIP export pipelines; `is_balanced = True` maintained to the cent.
- **Paginated UI rendering**: 30,000-row evidence view reduced DOM nodes from `13,099 → 470` (**-96.4%**) and tab switch latency from `12.8s → 1.76s`.

---

## Quickstart

### Option A: Docker (Recommended — 1 Command, Zero Local Dependencies)

```bash
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard
docker compose up --build
```

Open **`http://localhost:8000`** in your browser (API docs at `http://localhost:8000/docs`).
No API key is required — click **「载入演示样本」** in the bottom-left sidebar or upload your own `.xlsx` / `.xls` / `.csv` / `.tsv` files immediately.

> **Cloud Demo Deployment**: A ready-to-use [`render.yaml`](render.yaml) Blueprint is included for one-click deployment on [Render](https://render.com) (Docker runtime with dynamic `$PORT`, `/health` check, and zero-key offline demo mode).

### Option B: Local Development (Python 3.11+ & Node.js 20+)

```bash
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard

# 1. Backend dependencies
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt

# 2. Build frontend production bundle (single-port hosting)
cd web && npm ci && npm run build && cd ..

# 3. Optional: copy .env.example to .env if you want cloud/local LLM narrative polishing
cp .env.example .env

# 4. Launch single-port server (or double-click start.bat on Windows)
uvicorn src.api:app --host 127.0.0.1 --port 8000
```

For hot-reload frontend development, run `uvicorn src.api:app --reload` in terminal 1 and `cd web && npm run dev` in terminal 2 (`http://127.0.0.1:5173`).

### Run Automated Tests & Benchmarks

```bash
# Run all 113 offline tests (isolated tmp_path SQLite, zero network / zero token cost)
pytest -v

# Reproduce the seed=42 Ground-Truth precision benchmark
python -m benchmarks.evaluate

# Verify TypeScript compilation & split Vite production build
cd web && npm run build
```

---

## Project Structure

```text
ledger-guard/
├── Dockerfile                         # Multi-stage Node 20 + Python 3.11-slim single-port image
├── docker-compose.yml                 # One-command deployment with persistent SQLite volume
├── .github/workflows/ci.yml           # Dual-job CI (Python pytest + Web TypeScript/Vite build)
├── start.bat                          # Windows single-port launcher (http://127.0.0.1:8000)
├── src/
│   ├── __init__.py                    # Single-source APP_VERSION ("5.0.0")
│   ├── api.py                         # Slim FastAPI app assembly, CORS & web/dist SPA mount
│   ├── deps.py                        # Shared dependency providers & rule pipeline orchestration
│   ├── routers/                       # 6 clean domain routers
│   │   ├── system.py                  #   GET /health
│   │   ├── ingest.py                  #   Standard upload & 2-step universal ingest + templates
│   │   ├── batches.py                 #   Batch queries, re-audit, reviews, soft archive, logs
│   │   ├── reconcile.py               #   Bank reconciliation upload & SQL LEFT JOIN retrieval
│   │   ├── reports.py                 #   Audit reports, .docx export, 4-tab .xlsx workpaper, inquiries
│   │   └── rules_config.py            #   Category thresholds, vendor whitelist, custom keywords CRUD
│   ├── cleaner.py                     # CSV/XLSX parser, Chinese header aliases, calendar validation
│   ├── universal_ingest.py            # Multi-format parser, unmerge, header detection, YTD trial check
│   ├── rules.py                       # 6 deterministic anti-fraud & anomaly rules + risk scoring
│   ├── normalizer.py                  # Chinese corporate entity normalizer & Union-Find clustering
│   ├── reconciler.py                  # 5-round bank-to-book engine (VAT, fee, N:1 & 1:N subset-sum)
│   ├── storage.py                     # SQLite WAL persistence, non-destructive migrations, append-only logs
│   ├── audit_report_builder.py        # Deterministic structured findings, scoring matrix & action plan
│   ├── reporter.py                    # Offline / cloud-masked / local-LLM report orchestrator
│   ├── privacy.py                     # 3-tier outbound entity masking & raw memo stripping
│   ├── fact_verifier.py               # Deterministic post-generation voucher/row/amount verifier
│   ├── llm_client.py                  # Protocol-based OpenAI-compatible cloud & local model clients
│   ├── workpaper.py                   # 4-tab Excel audit workpaper generator
│   ├── exporter.py                    # Department-isolated inquiry .xlsx/.zip + formula injection guard
│   ├── report_docx.py                 # Formal Word (.docx) audit report exporter
│   ├── rule_registry.py               # Single-source rule metadata & spreadsheet formula sanitizer
│   └── schemas.py                     # Pydantic v2 request/response contracts
├── web/                               # React 18 + TypeScript + Tailwind v4 + Recharts workbench
│   ├── vite.config.ts                 # Vendor chunk splitting (react / charts / xlsx / icons)
│   └── src/
│       ├── App.tsx                    # Workbench shell, URL tab routing, batch switching & modals
│       ├── api.ts / types.ts          # Typed REST API client & domain interfaces
│       ├── pages/                     # Overview · Review · Ledger · Recon · Report
│       ├── components/                # Import · Reaudit · RulesPolicy · InquiryExport · ArchiveManager · Pagination
│       └── utils/                     # Voucher-line queue builder, integer-cent formatter, template builder
├── benchmarks/                        # Reproducible seed=42 ground-truth dataset & evaluation suite
├── scripts/                           # Sample data & 10k chaos stress generators / benchmarks
├── data/                              # Sample expense ledger & companion bank statement CSVs
├── docs/assets/                       # Live UI screenshots
└── tests/                             # 113 offline tests organized into 9 domain modules
    ├── test_api.py
    ├── test_benchmark.py
    ├── test_cleaner.py
    ├── test_privacy_and_fact_verifier.py
    ├── test_reconciler.py
    ├── test_reports_and_exports.py
    ├── test_rules.py
    ├── test_storage_and_governance.py
    └── test_universal_ingest.py
```

---

## Scope & Known Limitations

LedgerGuard is designed as a lightweight, self-hosted internal audit workbench rather than a full enterprise ERP:

- **Single-Node Storage & Auth**: Uses local SQLite in WAL mode (zero ops, great for single-auditor or small internal-audit teams up to tens of thousands of rows per batch). Multi-tenant RBAC, SSO authentication, and PostgreSQL clustering are intentionally out of scope in v5.0.
- **Currency Scope**: Amounts are stored in single-currency integer cents (`CNY ¥` formatting in UI/exports); multi-currency FX translation is not currently modeled.
- **Structured Data Focus**: Audits tabular accounting ledgers and bank statements; PDF/image invoice OCR and electronic tax bureau verification are outside the current scope.
- **Subset-Sum Bounds**: N-to-1 and 1-to-N reconciliation cap candidate bundle size (`max_bundle_size <= 8`) and candidate pool size per counterparty to guarantee bounded sub-second runtime without combinatorial blowup.

---

## License

Released under the [MIT License](LICENSE).
