# LedgerGuard（账本守卫）

[![CI](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml)
![Release](https://img.shields.io/badge/Release-v4.5-0057FF)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![React + TypeScript](https://img.shields.io/badge/React%2019%20%2B%20TypeScript-Vite%206-0057FF?logo=react&logoColor=white)
![Tests](https://img.shields.io/badge/Offline%20Tests-140%20Passed-059669)
![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)

> **确定性优先的企业费用与资金流水内部审计工作台（CAATs）** —— 覆盖「多格式万能账表导入与表内试算 → 6 大反舞弊与异常测试规则 → 银企 N 对 1 与增值税价税合计交叉核销 → 人工复核与不可变留痕 → 分部门审计问询单 / 4 页签 Excel 底稿 / Word 专项报告导出 → 审计级软归档」全流程。

---

## 为什么做这个项目？

- **真实财务表格格式高度杂乱**：一线审计员拿到的往往是多 Sheet `.xlsx`、老版 `.xls`、OA/网银导出的 HTML 伪装 `.xls`、GB18030 制表符 `.tsv`，夹杂横向合并标题栏、装饰抬头、小计/合计行、会计括号负数、借贷分列及一证多行分录。LedgerGuard 通过魔数探测、合并单元格展开、表头智能定位、合计行剥离试算与列映射模板复用，5 秒完成核对导入。
- **单表检查存在盲区，传统 1 对 1 对账误报高**：企业实务中普遍存在「出纳合并付款（N 对 1）」、「一般纳税人不含税入账 vs 含税银行付款（1%/3%/6%/9%/13% 增值税）」以及跨行小额手续费尾差。传统 1 对 1 精确对账会制造大量假差异。
- **纯大模型直接算账存在数据泄露与数值编造风险**：LedgerGuard 坚持 **「Python/SQL 确定性核算 + 三层脱敏/纯离线报告生成 + 后置事实核验」** 架构——所有金额计算（全链路 `Decimal` 与整数分）、分录级去重汇总、规则检测与银企勾稽均由确定性代码完成；即使启用外部大模型润色，也强制执行实体代号替换、阻断原始摘要文本外发，并在生成后逐项核验凭证号、行号与金额。

---

## 系统架构

```mermaid
flowchart LR
    WEB["React + TypeScript 审计工作台\n(web/ · 5 大视图 + 分页渲染 + 单层弹窗)"] -- "HTTP REST API" --> API["FastAPI 后端与静态托管\n(src/api.py + schemas.py)"]
    API --> INGEST["万能账表解析与清洗\n(universal_ingest.py + cleaner.py)"]
    INGEST --> RULES["确定性规则引擎\n(rules.py + normalizer.py + rule_registry.py)"]
    API --> RECON["银企多层核销引擎\n(reconciler.py · VAT 价税 + N对1 + 手续费)"]
    RULES --> DB["SQLite WAL 持久化\n(storage.py · 整数分 + 软归档 + 只追加留痕)"]
    RECON --> DB
    DB --> EXPORT["底稿与问询单导出\n(workpaper.py + exporter.py + report_docx.py)"]
    DB --> REPORT["结构化内部审计报告层\n(audit_report_builder.py + privacy.py + fact_verifier.py)"]
    EXPORT -- ".xlsx / .zip / .docx" --> WEB
    REPORT -- "离线标准报告 / 脱敏润色 + 事实核验" --> WEB
```

---

## 核心工程能力与实务特性

| 领域 | 核心实现 | 解决的业务与工程痛点 |
| :--- | :--- | :--- |
| **万能账表导入（v3.9）** | 魔数识别 `.xlsx/.xls/HTML伪装xls/.csv/.tsv`；合并单元格展开；横向通栏跳过与表头定位；小计/合计行剥离试算；借贷分列与会计括号负数归一化；模板签名自动复用 | 真实混沌财务表零预处理直接导入，且缺非核心列时自动降级分析并明示跳过程序 |
| **会计实务真实性（v3.8 / v4.4）** | **一证多行分录**按 `(voucher_id, row_number)` 精确汇总不覆盖；红字冲销 1 对 1 自动对冲；分科目审批权限线；差旅周末豁免；长期白名单往来单位与自定义敏感词库 | 贴合用友/金蝶多行凭证与企业真实授权矩阵，大幅压低机械规则误报 |
| **高精准单表规则（v2.1 / v3.2 / v4.3）** | 往来单位实体归一化聚类（并查集）查重与跨日拆单、卡线报销频次防误报检测、右偏对数 IQR（`log_iqr`）+ 小样本保护、非工作日及月末截止期测试、摘要敏感词检查 | 同一套 `seed=42` 评测集下，单表审计综合 F1 从 **72.3% → 98.3%** |
| **银企多层交叉核销（v2.2 / v3.3 / v4.4）** | 5 层严格核销：凭证号强匹配 → 1 对 1 容差精确匹配 → 小额手续费尾差 → **增值税价税合计（1%/3%/6%/9%/13%）** → 剪枝 DFS **N 对 1 合并付款核销** + 双边试算恒等式校验 | 兼容一般纳税人不含税入账、合并转账与手续费尾差，核销全程保持 `is_balanced = True` |
| **合规报告与隐私保护（v3.4 / v3.6 / v4.3）** | 确定性构建结构化审计发现、量化评级积分与整改计划表；支持 **纯离线标准模板 / 云端三层脱敏（阻断摘要外发）/ 本地私有模型** 三模式；后置凭证号/行号/金额确定性核验 | 无 API Key 即可产出完整正式报告；外发零真实单位名、零原始摘要、零数值偏差 |
| **底稿导出与审计治理（v2.3 / v4.3 / v4.4）** | 4 页签 Excel 底稿、Word（`.docx`）正式报告、按部门严格数据隔离的《审计问询单》（单部门 `.xlsx` / 全部门 `.zip` + Excel 公式注入防御）；只追加 `review_logs` & `batch_audit_logs`；审计级**软归档与归档箱恢复**；SQLite **WAL 并发模式** | 杜绝物理误删底稿、防止跨部门泄密与表格公式注入，满足内审不可篡改留痕要求 |
| **前端体验与万行性能（v4.0–v4.4）** | 亮蓝轻盈现代工作台（React 19 + TypeScript + Tailwind + Recharts）；前后端单端口托管（`start.bat`）；全列表分页渲染（万行压力测试 DOM 节点压降 **99%**）；双任务 CI（Python `pytest` + Node `npm run build`） | 万行混沌账表流畅交互无卡顿，杜绝“后端绿但前端编译失败”的 CI 盲区 |

---

## 快速启动指南

### 1. 克隆仓库并安装依赖

```powershell
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

cd web
npm ci
npm run build
cd ..
```

### 2. 配置环境变量（可选）

```powershell
Copy-Item .env.example .env
```

> 说明：**不配置任何 API Key 也可 100% 正常使用全部功能**（包括纯离线标准内部审计报告生成与 Word/Excel 导出）。如需启用脱敏后大模型润色或接入本地私有模型（如 Ollama/vLLM），在 `.env` 中配置 `LLM_API_KEY` 或 `LOCAL_LLM_BASE_URL` 即可。

### 3. 启动服务

- **方式 A（推荐 · Windows 单端口启动）**：
  直接双击仓库根目录的 [`start.bat`](start.bat)，或运行：
  ```powershell
  .\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
  ```
  浏览器访问 `http://127.0.0.1:8000` 即可使用现代 Web 工作台；接口文档位于 `http://127.0.0.1:8000/docs`。

- **方式 B（前后端热重载开发模式）**：
  - 终端 1：`.\.venv\Scripts\python.exe -m uvicorn src.api:app --reload`
  - 终端 2：`cd web && npm run dev`（访问 `http://127.0.0.1:5173`）

### 4. 运行全量自动化测试与前端校验

```powershell
# 全量 140 项离线自动化测试（零外网、零 Token 成本、tmp_path 隔离）
.\.venv\Scripts\python.exe -m pytest -v

# 前端 TypeScript 类型检查与生产构建
cd web
npm run build
```

---

## 定量评测与万行压力测试实测

### 1. 标注基准集精准度对比（`benchmarks/reports/v34_full_summary.md`，`seed=42`）

| 评测维度 | v2.0 基线 F1 | 升级后 F1 | 提升幅度 |
| :--- | ---: | ---: | ---: |
| **单表审计总体（凭证级）** | 72.3% | **98.3%** | **+26.0pp** |
| **规则 1：重复报销** | 63.2% | **100.0%** | **+36.8pp** |
| **规则 2：同日 / 跨日拆单** | 55.6% | **94.1%** | **+38.6pp** |
| **规则 3：大额异常波动（`IQR → log_iqr`）** | 41.4% | **100.0%** | **+58.6pp** |
| **银企对账差异检测（N 对 1 + 手续费容差）** | 50.0% | **100.0%** | **+50.0pp** |
| **报告后置事实核验对抗样本拦截率** | — | **10 / 10 (100.0%)** | **0 / 2 正常误杀** |

### 2. 万行混沌账表压力测试实测（`scripts/run_chaos_stress_benchmark.py`）

- 模拟输入：10,000+ 行多 Sheet 混沌 `.xlsx`（含横向合并大标题、空行、小计/合计行、括号负数、借贷分列、编码与脏行混合）+ 配套银行流水。
- 全链路后端导入 + 规则排查 + 银企核销 + 底稿/问询单/报告生成稳定通过，财务勾稽恒等式 `is_balanced = True`；前端明细账与银企对账引入分页后，DOM 节点数从 **130,000+ 降至 ~1,200**（下降 **99%**）。

---

## 核心 API 接口总览

| 分组 | 方法与路径 | 说明 |
| :--- | :--- | :--- |
| **系统状态** | `GET /health` | 服务健康检查 |
| **万能导入** | `POST /api/v1/ingest/inspect`、`POST /api/v1/ingest/commit`、`GET /api/v1/ingest/templates` | 多格式探测、表头/列映射预览、表内合计试算、确认导入与模板复用 |
| **上传与重审** | `POST /api/v1/audit/upload`、`POST /api/v1/batches/{id}/reaudit`、`POST /api/v1/batches/{id}/rerun-rules` | 标准上传、原地调参重审、规则变更后原地重算 |
| **批次查询与治理** | `GET /api/v1/batches`、`GET /api/v1/batches/{id}/{summary,alerts,expenses,metadata}` | 历史批次（支持 `include_archived`）、部门汇总、疑点、流水与持久化元数据 |
| **软归档与留痕** | `POST /api/v1/batches/{id}/{archive,restore}`、`GET /api/v1/batches/{id}/audit-logs`、`GET /api/v1/audit-logs/batches` | 审计级软归档、归档箱恢复与只追加批次生命周期留痕 |
| **银企对账** | `POST /api/v1/batches/{id}/reconcile`、`GET /api/v1/batches/{id}/reconciliation` | 支持 `.csv/.tsv/.xlsx/.xls`，含 N 对 1 合并核销、手续费容差与增值税价税合计匹配 |
| **复核与历史溯源** | `PATCH /api/v1/alerts/{id}/review`、`GET /api/v1/alerts/{id}/logs`、`GET /api/v1/vendors/history` | 人工复核处置、只追加复核轨迹与跨批次往来单位历史风险统计 |
| **企业规则配置** | `GET/PUT/DELETE /api/v1/rules/category-thresholds`、`.../whitelist`、`.../keywords` | 分科目审批权限线、长期白名单往来单位与自定义敏感词库管理 |
| **底稿与问询单** | `GET /api/v1/batches/{id}/workpaper`、`.../inquiries/departments`、`.../inquiries/export` | 4 页签 Excel 审计底稿、按部门隔离的 `.xlsx` / `.zip` 审计问询单 |
| **专项审计报告** | `GET /api/v1/reports/capabilities`、`POST /api/v1/batches/{id}/report`、`GET .../report`、`POST /api/v1/reports/export-docx` | 离线/脱敏/本地三模式报告生成、持久化读取与无状态 Word（`.docx`）导出 |

---

## 项目目录树

```text
ledger-guard/
├── .github/workflows/ci.yml           # 双任务 CI（Python pytest + Web TypeScript/Vite 构建）
├── start.bat                          # Windows 单端口启动脚本（http://127.0.0.1:8000）
├── benchmarks/                        # 离线标注评测集生成器与精度基线/对比报告
├── data/
│   ├── sample_expenses.csv            # 含多类预埋审计场景的模拟报销流水
│   └── sample_bank_statements.csv     # 配套外部银行对账单模拟数据
├── scripts/
│   ├── generate_sample_data.py        # 模拟报销流水生成脚本
│   ├── generate_bank_statements.py    # 配套银行对账单生成脚本
│   ├── generate_chaos_stress_data.py  # 万行混沌财务表与银行流水压测生成器
│   ├── run_chaos_stress_benchmark.py  # 万行全链路压力测试基准脚本
│   └── run_check.py                   # 命令行排查入口
├── src/                               # FastAPI 后端核心引擎
│   ├── api.py                         # REST API 路由、依赖注入与 web/dist 静态托管
│   ├── audit_report_builder.py        # 结构化内部审计报告骨架、量化积分与整改计划构建
│   ├── cleaner.py                     # CSV/Excel 解析、中文表头识别与清洗隔离
│   ├── exporter.py                    # 按部门隔离《审计问询单》(.xlsx/.zip) 与公式注入防御
│   ├── fact_verifier.py               # 报告后置确定性事实核验（凭证号/行号/金额）
│   ├── llm_client.py                  # LLM Protocol 抽象、云端与本地私有模型客户端
│   ├── normalizer.py                  # 通用中文企业往来单位归一化与并查集聚类
│   ├── privacy.py                     # 外发三层脱敏（实体代号替换 + 阻断原始摘要）
│   ├── reconciler.py                  # 银企分层核销引擎（VAT 价税 + N对1 + 手续费 + 恒等式）
│   ├── report_docx.py                 # 正式 Word（.docx）内部审计报告生成器
│   ├── reporter.py                    # 离线/脱敏/本地三模式报告编排与分录级汇总
│   ├── rule_registry.py               # 统一规则元数据与公式注入清洗共享模块
│   ├── rules.py                       # 6 大反舞弊与异常测试确定性规则引擎
│   ├── schemas.py                     # Pydantic 请求/响应数据契约
│   ├── storage.py                     # SQLite WAL 多表持久化、无损迁移、软归档与只追加留痕
│   ├── universal_ingest.py            # 多格式魔数探测、合并单元格展开与表内合计试算
│   └── workpaper.py                   # 4 页签标准 Excel 审计工作底稿生成器
├── web/                               # 现代 React + TypeScript + Tailwind 审计工作台
│   ├── package.json / package-lock.json
│   └── src/
│       ├── App.tsx                    # 亮蓝导航壳层、批次切换、单层弹窗编排与骨架屏
│       ├── api.ts / types.ts          # 强类型 REST API 封装与领域模型定义
│       ├── pages/                     # Overview / Review / Ledger / Recon / Report 五大页面
│       ├── components/                # Import / Reaudit / RulesPolicy / InquiryExport / ArchiveManager / PaginationBar
│       └── utils/                     # 分录级队列聚合、金额分格式化与 Excel 空白模板生成
├── frontend/                          # 遗留 Streamlit 原型工作台（保留兼容旧测试）
├── tests/                             # 130 项全量离线 pytest 测试套件（test_v01 ~ test_v44）
├── .env.example                       # 环境变量配置模板（无真实密钥）
├── LICENSE                            # MIT License
└── requirements.txt                   # 锁定版本的 Python 依赖清单
```

---

## 版本演进里程碑

- [x] **v0.1 – v1.0**：清洗隔离层、基础反舞弊规则、SQLite 整数分持久化、FastAPI REST API、大模型报告与 CI 流水线
- [x] **v2.1 – v2.3**：跨日拆单/期末突击/摘要敏感词/重要性门槛、银企对账、人工复核与 4 页签 Excel 底稿
- [x] **v3.1 – v3.6**：离线标注评测基准、往来单位归一化、`log_iqr` 稳健统计、N 对 1 银企核销、后置事实核验、结构化专项审计报告与全站准则术语统一
- [x] **v3.7 – v3.9**：中文财务表头 `.xlsx` 上传、红字冲销自动对冲、Word 导出、多格式万能导入（`.xls`/HTML 伪装 `.xls`/合并单元格/合计行试算/降级分析）
- [x] **v4.0 – v4.2**：独立 React + TypeScript 亮蓝工作台、批次持久化元数据/报告、原地调参重审与单端口托管（`start.bat`）
- [x] **v4.3**：外发三层脱敏与纯离线/本地模型报告、分科目审批线/卡线报销/白名单/自定义词库、按部门隔离《审计问询单》、只追加复核留痕、万行混沌账表压力测试与分页优化
- [x] **v4.4**：一证多行会计分录精确汇总、增值税价税合计银企匹配（1%/3%/6%/9%/13%）、审计级软归档与只追加批次留痕、SQLite WAL 并发模式与 CI 前端构建任务
- [x] **v4.5**：15k/30k 双档地狱级混沌压测排雷与实务增强——日历日期严格校验、隐形零宽空格清洗、TSV 孤立引号容错、用友未合并续行向下继承、`辅助核算-客商` 映射与 `本年累计` 试算优先、网银附言凭证号自动提取、银行 1 对 N 分批付款核销、报告页证据分页（DOM 降 96.4%）与 `Low` 低风险徽章修复

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
