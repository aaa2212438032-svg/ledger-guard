# LedgerGuard（账本守卫）

[![CI](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml)
![Release](https://img.shields.io/badge/Release-v2.0.0-1A56FF)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.69-FF4B4B?logo=streamlit&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)

> **确定性优先的财报与经营流水异常排查引擎** —— 覆盖“清洗隔离 → 5 大反舞弊规则 → 银企 1 对 1 交叉印证 → 人工复核留痕 → 4 页签 Excel 审计底稿 → 可溯源 AI 简报”全链路审计闭环。

---

## 演示预览

![LedgerGuard Demo](docs/assets/demo.gif)

> 提示：演示动图占位已预埋在 `docs/assets/demo.gif`，录屏放入后即可自动渲染；也可直接双击 `docs/preview.html` 离线预览静态界面。

---

## 为什么做这个项目？

- **人工抽查效率低、噪音大**：面对成百上千行报销流水，Excel 肉眼核对难以稳定识别跨日拆单避审、周末/期末突击报销、摘要敏感红旗词及类别内大额尖峰。
- **单表审计存在盲区**：仅看企业内部报销表无法发现“虚构报销未实际付款（有账无银）”或“账外私户转款（有银无账）”，必须引入外部银行对账单做 1 对 1 交叉核销。
- **纯大模型直接算账存在“算术幻觉”**：把原始账本直接丢给 LLM 极易出现加总错误或虚构凭证号。LedgerGuard 坚持 **“确定性规则算账 + 可溯源 AI 翻译”** 混合架构——所有金额核算、统计检验、银企核销与证据提取由 Python/SQL 确定性完成，大模型仅负责把结构化 JSON 翻译为管理层中文简报并强制标注凭证号与行号。

---

## 系统架构

```mermaid
flowchart LR
    UI["Streamlit 极简白底审计工作台\n(5 大视图 · frontend/app.py)"] -- "HTTP REST API (httpx)" --> API["FastAPI 路由与依赖注入\n(src/api.py + schemas.py)"]
    API --> CLEAN["清洗隔离层\n(src/cleaner.py)"]
    CLEAN --> RULES["5 大确定性规则引擎\n(src/rules.py)"]
    API --> RECON["银企 1 对 1 对账引擎\n(src/reconciler.py)"]
    RULES --> DB["SQLite 5 表持久化\n(src/storage.py · INTEGER 分 + LEFT JOIN)"]
    RECON --> DB
    DB --> WP["4 页签 Excel 审计底稿\n(src/workpaper.py · BytesIO)"]
    DB --> LLM["可溯源大模型报告层\n(src/reporter.py + llm_client.py)"]
    WP -- ".xlsx 二进制流" --> UI
    LLM -- "简报 + evidence_refs" --> UI
```

---

## 核心工程亮点与技术取舍

| 维度 | 工程实践与取舍 | 解决的关键问题 |
| :--- | :--- | :--- |
| **金融精度与去重口径** | 内存全链路 `Decimal` + SQLite 整数分（`amount_cents`）存储；涉险金额按 `voucher_id` 去重汇总；API 返回精确字符串 | 消除 `float` 精度漂移，防止同一凭证触发多条规则时重复计入风险敞口 |
| **5 大反舞弊规则 + 降噪** | 重复报销、滑动窗口跨日拆单（1–30 天）、按类别 IQR 四分位距大额尖峰、周末/月末突击检测、摘要敏感红旗词 + 重要性水平门槛过滤 | 抵抗极端假账的掩蔽效应，一键过滤低额统计噪音，突出高危真舞弊 |
| **银企 1 对 1 交叉印证** | 两轮核销（凭证号强匹配 → `(对手方, amount_cents)` 哈希分桶 + T+N 日期容差最小差匹配）+ 原生 SQL `LEFT JOIN` + 财务勾稽恒等式自检 | 识别有账无银、有银无账与金额不符，防止重复报销被单笔银行付款同时核销 |
| **无损迁移与底稿闭环** | `PRAGMA table_info` + `ALTER TABLE` 幂等增量迁移；`PATCH` 复核留痕；`openpyxl` + `BytesIO` 零落盘生成 4 页签 `.xlsx` 审计底稿 | 兼容老版本 SQLite 数据零丢失，打通“自动排查 → 人工复核 → 底稿归档”闭环 |
| **安全防御与零费用 CI** | 全量 `?` 参数化 SQL、`PRAGMA foreign_keys = ON`、前端全量 `html.escape()` 防 XSS、`FakeLLMClient` + `MockTransport` + 源码级零 `import src` 守卫 + GitHub Actions CI | **61 项**离线测试秒级跑绿，零外网依赖、零 Token 成本、真正前后端分离 |

---

## 5 分钟快速启动指南

### 1. 克隆仓库并准备虚拟环境

```powershell
git clone https://github.com/aaa2212438032-svg/ledger-guard.git
cd ledger-guard

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. 配置环境变量（可选）

```powershell
Copy-Item .env.example .env
```

> 说明：编辑 `.env` 填入 `LLM_API_KEY`（默认兼容 DeepSeek）即可启用 AI 风险简报功能。**不配置 Key 也能正常使用全部清洗、5 大规则排查、银企对账、人工复核、Excel 底稿导出以及全量离线测试**（调报告接口时会礼貌返回 HTTP `503` 提示）。

### 3. 双终端启动前后端服务

- **终端 1（启动 FastAPI 后端）**：
  ```powershell
  .\.venv\Scripts\python.exe -m uvicorn src.api:app --reload
  ```
  启动后可访问交互式 Swagger 文档：`http://127.0.0.1:8000/docs`

- **终端 2（启动 Streamlit 财务审计工作台）**：
  ```powershell
  .\.venv\Scripts\python.exe -m streamlit run frontend/app.py
  ```
  浏览器打开 `http://127.0.0.1:8501`，点击左侧 **「一键体验演示账单」** 即可体验完整审计工作台；切至 **「银企对账」** 页签点击 **「一键载入演示银行流水」** 体验多表核销；在 **「风险明细与脏数据」** 逐条复核后点击右上角 **「导出 Excel 底稿 (.xlsx)」**。

### 4. 运行全量自动化测试

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

当前共 **61 项** 离线自动化测试，覆盖 v0.1–v2.3 全链路（清洗查重、拆单/IQR/时间/红旗词规则、SQLite 多表存储与无损迁移、银企 1 对 1 对账与 `LEFT JOIN`、REST API、大模型 Mock、Excel 底稿反序列化校验及前端客户端/XSS/架构守卫）。

---

## API 接口总览（共 10 个）

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 健康检查，返回服务状态与版本号 |
| `POST` | `/api/v1/audit/upload` | 上传 `.csv` 报销流水，支持跨日拆单窗口、重要性门槛、时间与红旗词开关（默认参数 100% 向后兼容） |
| `GET` | `/api/v1/batches/{batch_id}/summary` | 通过 SQLite SQL 聚合查询指定批次各部门报销笔数与总金额 |
| `GET` | `/api/v1/batches/{batch_id}/alerts` | 查询指定批次落库的全部审计告警（含人工复核状态、复核人与时间戳） |
| `GET` | `/api/v1/batches/{batch_id}/expenses` | 查询指定批次全部合法入库的原始费用流水明细 |
| `POST` | `/api/v1/batches/{batch_id}/report` | 先查库校验（不存在返回 `404`），再调用大模型生成可溯源中文风险简报 |
| `POST` | `/api/v1/batches/{batch_id}/reconcile` | 上传外部银行对账单 `.csv`，执行两轮 1 对 1 银企核销并幂等落库 |
| `GET` | `/api/v1/batches/{batch_id}/reconciliation` | 通过原生 SQL `LEFT JOIN` 查询指定批次的银企对账汇总与逐条明细 |
| `PATCH` | `/api/v1/alerts/{alert_id}/review` | 更新单条告警的人工复核状态（`PENDING`/`CONFIRMED`/`FALSE_POSITIVE`）、复核人与核查说明 |
| `GET` | `/api/v1/batches/{batch_id}/workpaper` | 内存生成并导出指定批次的 4 页签标准 Excel 审计底稿（`.xlsx`） |

---

## 项目目录树

```text
ledger-guard/
├── .github/workflows/ci.yml           # GitHub Actions 持续集成流水线
├── .streamlit/config.toml             # Streamlit 极简白底主题配置
├── data/
│   ├── sample_expenses.csv            # 含 8 类预埋审计地雷的 200 条模拟报销流水
│   └── sample_bank_statements.csv     # 含 5 类银企对账场景的 192 条配套银行流水
├── docs/
│   ├── assets/                        # README 演示动图与静态资源目录
│   └── preview.html                   # 零依赖离线静态界面预览页
├── frontend/                          # 独立前端（零 import src，纯 HTTP 通信）
│   ├── api_client.py                  # httpx REST API 客户端封装（含文件下载）
│   ├── app.py                         # Streamlit 5 标签审计工作台主编排
│   ├── charts.py                      # Plotly 极简白底定制图表层
│   ├── demo_data.py                   # 报销流水与银行流水一键演示数据提供器
│   ├── metrics.py                     # 按凭证去重的涉险金额与趋势指标计算层
│   └── styles.py                      # 极简白底 CSS 视觉系统与 html.escape 防 XSS 渲染器
├── scripts/
│   ├── generate_sample_data.py        # 模拟报销流水与审计地雷生成脚本
│   ├── generate_bank_statements.py    # 配套银行对账单模拟数据生成脚本
│   └── run_check.py                   # 命令行排查入口（含 SQLite 落库与汇总）
├── src/                               # 后端核心引擎
│   ├── api.py                         # FastAPI 路由与依赖注入（10 个接口）
│   ├── cleaner.py                     # utf-8-sig 读取、文本规范化与脏数据隔离
│   ├── llm_client.py                  # LLM Protocol 抽象与 OpenAI 兼容实现
│   ├── reconciler.py                  # 银企两轮 1 对 1 对账引擎与恒等式校验
│   ├── reporter.py                    # 纯函数 Prompt 构建与确定性证据提取
│   ├── rules.py                       # 5 大反舞弊确定性规则引擎与重要性降噪
│   ├── schemas.py                     # Pydantic 请求/响应数据契约
│   ├── storage.py                     # 原生 SQLite 5 表持久化、无损迁移与 LEFT JOIN 查询
│   └── workpaper.py                   # openpyxl 4 页签标准 Excel 审计底稿生成器
├── tests/                             # 61 项全量离线 pytest 测试套件
│   ├── test_v01_basic.py
│   ├── test_v012_rules.py
│   ├── test_v02_storage.py
│   ├── test_v03_api.py
│   ├── test_v04_report.py
│   ├── test_v05_frontend_client.py
│   ├── test_v21_advanced_rules.py
│   ├── test_v22_reconciliation.py
│   └── test_v23_review_workpaper.py
├── .env.example                       # 环境变量配置模板（无真实密钥）
├── .gitignore
├── LICENSE                            # MIT License
└── requirements.txt                   # 锁定版本的第三方依赖清单
```

---

## 版本演进与后续规划（Roadmap）

### 已完成里程碑（v0.1 → v2.0.0）
- [x] **v0.0.1 – v0.1.2**：工程骨架、虚拟环境隔离、清洗隔离层、重复报销 / 拆单 / IQR 大额尖峰检测
- [x] **v0.2 – v0.4**：原生 SQLite 持久化（整数分 + 外键）、FastAPI REST API、可溯源大模型风险简报
- [x] **v0.5 – v1.0.0**：前后端分离工作台、GitHub Actions CI 流水线、开源文档与 `v1.0.0` 封版
- [x] **v2.1**：滑动窗口跨日拆单、周末/期末突击、摘要红旗词、重要性水平降噪与极简白底 SaaS 工作台重构
- [x] **v2.2**：多表交叉印证——银企两轮 1 对 1 核销引擎、SQLite `LEFT JOIN` 持久化与前端「银企对账」工作台
- [x] **v2.3 / v2.0.0**：老库无损增量迁移、告警人工复核留痕闭环与 4 页签标准 Excel 审计底稿一键导出

### 后续可扩展方向（v3.0）
- [ ] **本福特定律（Benford's Law）** 首位数分布异常检测
- [ ] **Docker / docker-compose** 一键容器化部署与云端在线演示
- [ ] **Text-to-SQL** 自然语言安全只读查库助手
- [ ] 多批次趋势对比与自动化定时巡检通知

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
