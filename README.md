# LedgerGuard（账本守卫）

[![CI](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/aaa2212438032-svg/ledger-guard/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-1.69-FF4B4B?logo=streamlit&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B.svg)

> **确定性优先的财报与经营流水异常排查引擎** —— 用可验证的规则与精确算术守住账本底线，用可溯源的大模型简报提升管理层决策效率。

---

## 演示预览

![LedgerGuard Demo](docs/assets/demo.gif)

> 提示：演示动图占位已预埋在 `docs/assets/demo.gif`，录屏放入后即可自动渲染。

---

## 为什么做这个项目？

- **人工抽查效率低、易遗漏**：面对成百上千行报销流水，Excel 肉眼核对很难稳定识别重复报销、拆单避审与跨类别异常高额支出。
- **脏数据容易拖垮传统脚本**：真实导出的 CSV 常混杂 BOM 隐形字符、首尾空白、金额漏填或负数录错，缺乏隔离机制会中断整批排查。
- **纯大模型直接算账存在“算术幻觉”**：把原始账本直接丢给 LLM，极易出现加总错误、虚构凭证号或不可复现结论。LedgerGuard 采用 **“确定性规则算账 + 可溯源 AI 翻译”** 的混合架构——所有金额计算、统计检验与证据提取由 Python/SQL 完成，大模型仅负责将确定性 JSON 转化为管理层中文简报并强制标注凭证号与行号。

---

## 系统架构

```mermaid
flowchart LR
    UI["Streamlit 财务审计工作台\n(frontend/app.py)"] -- "HTTP REST API (httpx)" --> API["FastAPI 路由与依赖注入\n(src/api.py + schemas.py)"]
    API --> CLEAN["清洗隔离层\n(src/cleaner.py)"]
    CLEAN --> RULES["确定性规则引擎\n(src/rules.py)"]
    RULES --> DB["SQLite 持久化\n(src/storage.py · INTEGER 分)"]
    DB --> LLM["可溯源大模型报告层\n(src/reporter.py + llm_client.py)"]
    LLM -- "简报 + evidence_refs" --> UI
```

---

## 核心工程亮点与技术取舍

| 维度 | 工程实践与取舍 | 解决的关键问题 |
| :--- | :--- | :--- |
| **金融精度防漂移** | 内存全链路 `Decimal` + SQLite 整数分（`amount_cents`）存储，API 响应返回精确字符串（如 `"70038.86"`） | 彻底消除二进制 `float`（IEEE 754）导致的金额比较失真与累加尾差 |
| **鲁棒统计选型** | 按费用类别 `category` 分组采用 **IQR 四分位距**（`Q3 + 1.5 * IQR`）替代均值 ± 3σ | 抵抗极端假账对均值的拉偏（掩蔽效应），并对小样本和 `IQR == 0` 做好防误报保护 |
| **安全与边界防御** | 全量 `?` 参数化 SQL、显式 `PRAGMA foreign_keys = ON;`、前端 `html.escape()` 转义、`utf-8-sig` 剥离 BOM、`.env` 外置密钥 | 防范 SQL 注入、参照完整性破坏、存储型 XSS 注入与 API Key 泄漏 |
| **零费用高可测架构** | FastAPI `dependency_overrides` + `tmp_path` 临时库 + `FakeLLMClient` + `httpx.MockTransport` + 源码级禁 `import src` 守卫测试 + GitHub Actions CI | 35 项离线测试秒级跑绿，零外网依赖、零 Token 成本、前后端真正解耦 |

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

> 说明：编辑 `.env` 填入 `LLM_API_KEY`（默认兼容 DeepSeek）即可启用 AI 风险简报生成功能。**不配置 Key 也能正常使用全部数据清洗、规则排查、SQLite 持久化、可视化大屏以及全量离线测试**（调报告接口时会礼貌返回 HTTP `503` 提示）。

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
  浏览器打开后点击左侧 **「加载演示账单」**，即可通过真实 HTTP API 体验完整审计闭环（也可以直接双击 `docs/preview.html` 离线预览静态界面）。

### 4. 运行全量自动化测试

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

当前共 **35 项** 离线自动化测试，覆盖 v0.1 清洗查重、v0.1.2 拆单/IQR 规则、v0.2 SQLite 持久化与聚合、v0.3 REST API、v0.4 可溯源大模型 Mock 以及 v0.5 前端客户端/XSS/架构守卫。

---

## API 接口总览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 健康检查，返回服务状态与版本号 |
| `POST` | `/api/v1/audit/upload` | 上传 `.csv` 报销流水，执行清洗、3 条规则排查并原子落库 |
| `GET` | `/api/v1/batches/{batch_id}/summary` | 通过 SQLite SQL 聚合查询指定批次各部门报销笔数与总金额 |
| `GET` | `/api/v1/batches/{batch_id}/alerts` | 查询指定批次落库的全部结构化审计告警 |
| `GET` | `/api/v1/batches/{batch_id}/expenses` | 查询指定批次全部合法入库的原始费用流水明细 |
| `POST` | `/api/v1/batches/{batch_id}/report` | 先查库校验（不存在返回 `404`），再调用大模型生成可溯源风险简报 |

---

## 项目目录树

```text
ledger-guard/
├── .github/workflows/ci.yml      # GitHub Actions 持续集成流水线
├── .streamlit/config.toml        # Streamlit 暗黑金融主题配置
├── data/
│   └── sample_expenses.csv       # 含 4 类预埋审计地雷的 200 条模拟流水
├── docs/
│   ├── assets/                   # README 演示动图与静态资源目录
│   └── preview.html              # 零依赖离线静态界面预览页
├── frontend/                     # 独立前端（零 import src，纯 HTTP 通信）
│   ├── api_client.py             # httpx REST API 客户端封装
│   ├── app.py                    # Streamlit 宽屏风控大屏主编排
│   ├── charts.py                 # Plotly 暗黑定制图表层
│   ├── demo_data.py              # 一键演示账单提供器
│   └── styles.py                 # CSS 视觉系统与 html.escape 防 XSS 渲染器
├── scripts/
│   ├── generate_sample_data.py   # 模拟脏账本与审计地雷生成脚本
│   └── run_check.py              # 命令行排查入口（含 SQLite 落库与汇总）
├── src/                          # 后端核心引擎
│   ├── api.py                    # FastAPI 路由与依赖注入
│   ├── cleaner.py                # utf-8-sig 读取、文本规范化与脏数据隔离
│   ├── llm_client.py             # LLM Protocol 抽象与 OpenAI 兼容实现
│   ├── reporter.py               # 纯函数 Prompt 构建与确定性证据提取
│   ├── rules.py                  # 重复报销、疑似拆单、IQR 大额尖峰规则
│   ├── schemas.py                # Pydantic 请求/响应数据契约
│   └── storage.py                # 原生 SQLite 持久化与部门聚合查询
├── tests/                        # 35 项全量离线 pytest 测试套件
│   ├── test_v01_basic.py
│   ├── test_v012_rules.py
│   ├── test_v02_storage.py
│   ├── test_v03_api.py
│   ├── test_v04_report.py
│   └── test_v05_frontend_client.py
├── .env.example                  # 环境变量配置模板（无真实密钥）
├── .gitignore
├── LICENSE                       # MIT License
└── requirements.txt              # 锁定版本的第三方依赖清单
```

---

## 版本演进与后续规划（Roadmap）

### 已完成里程碑（v0.1 → v1.0）
- [x] **v0.0.1**：工程骨架搭建、虚拟环境隔离与带 4 类审计地雷的模拟账本生成器
- [x] **v0.1**：纯标准库数据清洗隔离层与重复报销检测（`Decimal` + `pytest`）
- [x] **v0.1.2**：疑似拆单检测（5000 元审批线）与按类别 IQR 大额异常尖峰检测
- [x] **v0.2**：原生 SQLite 持久化层、外键约束、整数分存储与 SQL 聚合查询
- [x] **v0.3**：FastAPI REST API 封装、Pydantic 数据契约与 Swagger 自动文档
- [x] **v0.4**：可溯源大模型风险简报编排层与零费用离线 Mock 测试
- [x] **v0.5**：前后端分离财务审计工作台（Streamlit + Plotly + XSS 防护 + 原始流水明细下钻）
- [x] **v0.9**：GitHub Actions 自动化 CI 流水线与实时状态徽章
- [x] **v1.0.0**：工程级 README、MIT License 与开源封版准备

### 后续可扩展方向（v2.0）
- [ ] **本福特定律（Benford's Law）** 首位数分布异常检测
- [ ] **Docker / docker-compose** 一键容器化部署
- [ ] **Text-to-SQL** 自然语言安全只读查库助手
- [ ] 历史批次对比看板与 PDF 审计报告导出

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
