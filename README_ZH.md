<div align="center">

# LedgerGuard（账本守卫）

**确定性优先的企业费用与资金流水内部审计工作台（CAATs）**

[English](README.md) | 简体中文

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

**LedgerGuard（账本守卫）** 是一套面向企业内审实务的计算机辅助审计工作台（CAATs）。覆盖「多格式不规范账表解析与表内试算 → 6 大确定性反舞弊及异常测试程序 → 银企多层交叉核销（增值税价税合计 / 手续费容差 / N 对 1 合并付款 / 1 对 N 分批付款）→ 人工复核与不可变轨迹留痕 → 分部门隔离《审计问询单》、4 页签 Excel 审计工作底稿与 Word（`.docx`）专项内部审计报告导出 → 审计级软归档」全流程，**不配置任何大模型密钥亦可 100% 离线完整运行**。

<p align="center">
  <img src="docs/assets/demo.gif" alt="LedgerGuard 工作台全流程动态演示" width="100%" />
</p>

<details>
<summary><b>查看高清静态截图（概览 · 分屏疑点复核台 · 银企对账核验 · 专项内部审计报告）</b></summary>
<br />

| 内部审计概览看板 | 疑点调查与复核工作台 |
| :---: | :---: |
| <img src="docs/assets/overview.png" alt="LedgerGuard 内部审计概览看板" width="100%" /> | <img src="docs/assets/review.png" alt="疑点调查与复核工作台" width="100%" /> |

| 银企多层交叉核销 | 专项内部审计报告与证据索引 |
| :---: | :---: |
| <img src="docs/assets/reconciliation.png" alt="银企多层交叉核销" width="100%" /> | <img src="docs/assets/report.png" alt="专项内部审计报告与支持性证据索引" width="100%" /> |

</details>

---

## 核心工程架构（三大差异化底座）

不同于“把表格直接喂给大模型提问”的脆弱演示原型，LedgerGuard 坚持 **「确定性程序负责 100% 金额核算与证据溯源，可选大模型仅在严格脱敏与事实核验约束下填充叙述槽位」** 的工程架构：

### 1. 隐私优先与防数值编造的审计报告链路
- **默认纯离线运行**：内置依据《中国内部审计具体准则》设计的结构化审计发现、量化积分评级与整改行动计划引擎（`src/audit_report_builder.py`），无外网、无 API Key 也可完整出具正式专项报告并导出 `.docx` 与 `.md`；同时支持接入本地私有化模型（Ollama / vLLM）。
- **外发三层脱敏（`src/privacy.py`）**：启用云端模型润色时，`AuditSanitizer` 自动将真实往来单位、部门与经办人替换为编号代号（`往来单位_01`、`部门_01`…），**默认阻断原始自由文本摘要外发（`strip_raw_notes=True`）**，并在接收返回文本后按占位符长度降序无损还原，彻底杜绝前缀撞车（`_1` 误伤 `_10`）。
- **确定性后置事实核验（`src/fact_verifier.py`）**：基于标准库正则与 `Decimal` 在 **1 毫秒内** 将报告正文中引用的每一笔凭证号、原始行号与金额与底层白名单逐项比对，检出偏差时自动发起定向纠偏重试（**10 / 10 对抗篡改样本 100% 拦截，0 / 2 正常样本误拦截**）。

### 2. 零浮点会计实务与五层银企交叉核销引擎
- **全链路精确整数分核算**：清洗、SQLite 持久化、SQL 部门汇总、银企对账与底稿导出全程采用 `Decimal` 与整数分（`amount_cents`），杜绝浮点精度漂移。
- **贴合真实账务形态**：按 `(voucher_id, row_number)` 精确索引**一证多行会计分录**，避免多行分录互相覆盖；支持**红字冲销 1 对 1 自动对冲**、分科目审批权限线、差旅周末豁免、卡线频次防误报检测、长期白名单往来单位与自定义敏感词库。
- **五层银企对账核销引擎（`src/reconciler.py`）**：
  1. **第 1 轮（凭证号强匹配）**：直接关联凭证号 + 网银附言正则提取凭证号 + 一证多行整证合计核销；
  2. **第 2 轮（1 对 1 容差精确匹配）**：往来单位名称归并 + 结算期宽限天数匹配；
  3. **第 3 轮（增值税价税合计匹配，优先于手续费容差）**：精准识别 `1% / 3% / 6% / 9% / 13%` 价税差异（允许 ±1 分进位误差）；
  4. **第 3.5 轮（小额银行手续费容差）**：自动吸收跨行转账小额手续费尾差，大额真实差错仍严格标示；
  5. **第 4 & 4.5 轮（剪枝子集和 DFS 合并/分批核销）**：同时支持出纳 **N 对 1 合并付款** 与大额合同 **1 对 N 分批付款** 核销，并全程强制校验双边试算平衡恒等式（`is_balanced = True`）。

### 3. 混沌财务表万能导入与审计治理留痕
- **多格式万能解析引擎（`src/universal_ingest.py`）**：通过文件头魔数自动识别多 Sheet `.xlsx`、老版二进制 `.xls`、OA/网银导出的 HTML 伪装 `.xls` 以及 GB18030 `.csv`/`.tsv`（兼容未闭合双引号）；自动展开合并单元格、跳过横向合并标题栏、向下继承用友/金蝶未合并多行续行、剥离零宽不可见字符（`\u200b` / `\ufeff`）、校验真实公历日期（精准隔离 `2026-02-30`）、兼容借贷分列与会计括号负数 `(1,280.00)`、剥离小计/本月合计/本年累计行完成表内试算，并支持表头映射模板签名复用与缺列降级分析。
- **审计级治理与底稿输出（`src/storage.py`、`src/exporter.py`）**：SQLite **WAL 并发模式**（强制外键约束与幂等无损迁移）、批次**软归档与归档箱恢复**、只追加（Append-only）的 `review_logs` 与 `batch_audit_logs`、跨批次往来单位历史风险计数、4 页签 Excel 审计工作底稿以及按部门严格隔离的《审计问询单》（`.xlsx` / `.zip`，内置 Excel 公式注入防御）。

---

## 系统架构

```mermaid
flowchart LR
    WEB["React 18 + TypeScript 审计工作台\n(web/ · Vite 分包构建 + 全列表分页)"] -- "HTTP REST API" --> API["FastAPI 应用装配层\n(src/api.py + src/deps.py)"]
    API --> ROUTERS["6 大领域路由器\n(system · ingest · batches · reconcile · reports · rules_config)"]
    ROUTERS --> INGEST["万能账表解析与清洗\n(universal_ingest.py · cleaner.py)"]
    INGEST --> RULES["确定性审计规则引擎\n(rules.py · normalizer.py · rule_registry.py)"]
    ROUTERS --> RECON["银企五层核销引擎\n(reconciler.py · 增值税 · 手续费 · N对1/1对N)"]
    RULES --> DB["SQLite WAL 持久化\n(storage.py · 整数分 · 软归档 · 只追加留痕)"]
    RECON --> DB
    DB --> EXPORT["底稿、问询单与 Word 导出\n(workpaper.py · exporter.py · report_docx.py)"]
    DB --> REPORT["结构化报告与核验层\n(audit_report_builder.py · privacy.py · fact_verifier.py)"]
    EXPORT -- ".xlsx / .zip / .docx" --> WEB
    REPORT -- "纯离线 / 三层脱敏润色 + 事实核验" --> WEB
```

---

## 定量评测与万行混沌压力测试

### 1. 可复现标注基准集对比（`seed=42`，1,000+ 笔流水）

运行 `python -m benchmarks.evaluate` 可完整复现以下指标（[完整对比报告](benchmarks/reports/v34_full_summary.md)）：

| 评测维度 | 基线 (v2.0) F1 | 升级后 F1 | 提升幅度 | 误报/漏报变化 |
| :--- | ---: | ---: | ---: | :---: |
| **单表审计总体（凭证级）** | 72.3% | **98.3%** | **+26.0 pp** | FP `17 → 1` · FN `16 → 1` |
| 规则 1：重复入账与报销（往来单位实体归一化） | 63.2% | **100.0%** | **+36.8 pp** | FN `14 → 0` |
| 规则 2：同日 / 跨日拆分规避审批 | 55.6% | **94.1%** | **+38.6 pp** | FP `9 → 1` · FN `7 → 1` |
| 规则 3：大额异常波动（`IQR → log_iqr` + 小样本保护） | 41.4% | **100.0%** | **+58.6 pp** | FP `17 → 0` |
| **银企对账差异检测（N 对 1 + 手续费容差）** | 50.0% | **100.0%** | **+50.0 pp** | FP `38 → 0` |
| **报告后置事实核验（对抗篡改测试集）** | — | **10 / 10 (100%)** | `0.96 ms` | 正常报告 **0 / 2** 误拦截 |

### 2. 15,000 行 & 30,000 行混沌压力测试实测
基于真实多 Sheet ERP 混沌账表（含隐藏页签、12 行装饰抬头、合并单元格、未合并续行、`\u200b` 隐形空格、非法公历日期 `2026-02-30`、GB18030 HTML 伪装 `.xls`、含未闭合双引号 `.tsv`）叠加 10 线程并发读写验证：
- 导入、规则扫描、银企对账、底稿与报告生成全链路 **0 崩溃**，双边试算恒等式 `is_balanced = True` 精确到分；
- 30,000 行批次下报告页证据索引启用分页后，DOM 节点数从 `13,099` 降至 `470`（下降 **96.4%**），页面切换耗时从 `12.8s` 压降至 `1.76s`。

---

## 快速启动

### 方式一：Docker 容器运行（推荐 · 零环境配置）

```bash
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard
docker compose up --build
```

浏览器打开 **`http://localhost:8000`** 即可使用（接口文档位于 `http://localhost:8000/docs`）。
无需配置 API Key，点击侧边栏底部 **「载入演示样本」** 或直接导入 `.xlsx` / `.xls` / `.csv` / `.tsv` 账表即可体验全流程。

> **云端在线 Demo 部署**：仓库已附带 [`render.yaml`](render.yaml) 蓝图文件，可在 [Render](https://render.com) 上直接通过 Docker 运行时一键部署纯离线演示站（自动适配动态 `$PORT` 与 `/health` 健康检查）。

### 方式二：本地源码运行（Python 3.11+ & Node.js 20+）

```bash
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard

# 1. 安装后端依赖
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt

# 2. 构建前端生产静态资源（单端口托管）
cd web && npm ci && npm run build && cd ..

# 3. 可选：如需启用云端脱敏润色或本地 Ollama/vLLM 模型，复制配置模板
cp .env.example .env

# 4. 启动单端口服务（Windows 也可直接双击 start.bat）
uvicorn src.api:app --host 127.0.0.1 --port 8000
```

如需前后端热重载开发模式：终端 1 运行 `uvicorn src.api:app --reload`，终端 2 运行 `cd web && npm run dev`（访问 `http://127.0.0.1:5173`）。

### 运行离线测试与基准评测

```bash
# 运行全部 113 项离线自动化测试（tmp_path 隔离临时库，零外网、零 Token 成本）
pytest -v

# 复现 seed=42 精准度评测报告
python -m benchmarks.evaluate

# 校验前端 TypeScript 编译与分包生产构建
cd web && npm run build
```

---

## 项目目录结构

```text
ledger-guard/
├── Dockerfile                         # 多阶段 Node 20 + Python 3.11-slim 单端口镜像
├── docker-compose.yml                 # 持久化 SQLite 卷的一条命令部署编排
├── .github/workflows/ci.yml           # 双任务 CI（Python pytest + Web TypeScript/Vite 构建）
├── start.bat                          # Windows 单端口启动脚本（http://127.0.0.1:8000）
├── src/
│   ├── __init__.py                    # 统一版本源 APP_VERSION ("5.0.0")
│   ├── api.py                         # 薄 FastAPI 装配入口、CORS 配置与 web/dist 静态托管
│   ├── deps.py                        # 共享依赖注入与规则管线编排
│   ├── routers/                       # 6 大领域路由模块
│   │   ├── system.py                  #   健康检查 GET /health
│   │   ├── ingest.py                  #   标准上传与两步万能导入 / 模板管理
│   │   ├── batches.py                 #   批次查询、原地重审、复核留痕、软归档与历史溯源
│   │   ├── reconcile.py               #   银企对账上传与 SQL LEFT JOIN 查询
│   │   ├── reports.py                 #   专项报告生成、Word 导出、4 页签底稿与分部门问询单
│   │   └── rules_config.py            #   分科目审批线、长期白名单与自定义敏感词 CRUD
│   ├── cleaner.py                     # CSV/XLSX 解析、中文财务表头识别与日历日期校验
│   ├── universal_ingest.py            # 多格式魔数解析、合并单元格展开、表头定位与表内试算
│   ├── rules.py                       # 6 大确定性反舞弊与异常测试规则及综合风险评分
│   ├── normalizer.py                  # 通用中文企业往来单位归一化与并查集聚类
│   ├── reconciler.py                  # 五层银企核销引擎（增值税、手续费、N对1与1对N）
│   ├── storage.py                     # SQLite WAL 多表持久化、无损迁移与只追加日志
│   ├── audit_report_builder.py        # 结构化审计发现骨架、量化评级积分与整改行动计划
│   ├── reporter.py                    # 离线 / 脱敏云端 / 本地模型三模式报告编排
│   ├── privacy.py                     # 外发三层脱敏（实体代号替换 + 阻断原始摘要）
│   ├── fact_verifier.py               # 后置确定性事实核验（凭证号 / 行号 / 金额）
│   ├── llm_client.py                  # Protocol 抽象的云端与本地私有模型客户端
│   ├── workpaper.py                   # 4 页签标准 Excel 审计工作底稿生成器
│   ├── exporter.py                    # 按部门隔离《审计问询单》（.xlsx/.zip）与公式注入防御
│   ├── report_docx.py                 # 正式 Word（.docx）专项内部审计报告导出
│   ├── rule_registry.py               # 统一规则元数据与表格公式注入清洗共享模块
│   └── schemas.py                     # Pydantic v2 请求与响应数据契约
├── web/                               # React 18 + TypeScript + Tailwind v4 + Recharts 工作台
│   ├── vite.config.ts                 # 第三方依赖分包配置（react / charts / xlsx / icons）
│   └── src/
│       ├── App.tsx                    # 导航壳层、URL 页签路由、批次切换与单层弹窗编排
│       ├── api.ts / types.ts          # 强类型 REST API 封装与领域类型定义
│       ├── pages/                     # 概览 · 疑点复核 · 明细账 · 银企对账 · 审计报告
│       ├── components/                # 导入向导 · 原地重审 · 规则策略 · 问询导出 · 归档管理 · 分页条
│       └── utils/                     # 分录级队列聚合、整数分格式化与空白模板生成
├── benchmarks/                        # 可复现 seed=42 标注评测集与基线对比报告
├── scripts/                           # 模拟数据与万行混沌压力测试脚本
├── data/                              # 预埋典型场景的模拟报销明细与银行对账单样本
├── docs/assets/                       # 实机高清界面截图
└── tests/                             # 按领域组织的 9 个离线自动化测试模块（共 113 项测试）
```

---

## 适用边界与当前局限

为便于技术评估，明确列出 v5.0 的设计边界：

- **单机轻量定位**：持久化采用本地 SQLite WAL 模式，适合个人审计师或小型内审团队单机/内网部署（已验证单批次 3 万行流畅运行）；多租户权限体系（RBAC）、企业 SSO 登录与 PostgreSQL 集群部署不在当前版本范围内。
- **单一本位币核算**：金额按单一币种整数分（默认人民币 `¥`）精确计量，暂未内置多币种汇率折算模块。
- **结构化账表范畴**：聚焦电子费用明细账与银行流水交叉核查，暂不包含纸质/PDF 发票 OCR 识别与税务发票真伪查验。
- **组合核销计算边界**：N 对 1 与 1 对 N 子集和搜索将单组最大笔数限制在 `max_bundle_size <= 8` 并约束单往来单位候选池上限，以换取可控的毫秒级响应，避免组合爆炸。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
