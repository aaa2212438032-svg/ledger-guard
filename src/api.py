"""LedgerGuard FastAPI 应用装配入口。

将路由按领域拆分至 `src/routers/`，本模块负责：
- FastAPI 实例初始化与 SQLite WAL 幂等建表生命周期；
- CORS 跨域策略配置；
- 注册 6 大领域路由器（系统 / 导入 / 批次治理 / 银企对账 / 报告与底稿 / 规则配置）；
- 挂载 `web/dist` 生产静态资源与单页应用（SPA）回退路由；
- 透出 `APP_VERSION`、`DEFAULT_DB_PATH`、`get_db_path`、`get_llm_client` 保持向后兼容。
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src import APP_VERSION
from src.deps import DEFAULT_DB_PATH, PROJECT_ROOT, get_db_path, get_llm_client
from src.routers import batches, ingest, reconcile, reports, rules_config, system
from src.storage import init_db

__all__ = [
    "APP_VERSION",
    "DEFAULT_DB_PATH",
    "PROJECT_ROOT",
    "app",
    "get_db_path",
    "get_llm_client",
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """服务启动时幂等初始化默认 SQLite 数据库表结构。"""
    init_db(DEFAULT_DB_PATH)
    yield


app = FastAPI(
    title="LedgerGuard API",
    version=APP_VERSION,
    description="Deterministic-first internal audit & bank reconciliation workbench API.",
    lifespan=lifespan,
)

_DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
_extra_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=[*_DEFAULT_CORS_ORIGINS, *_extra_origins],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# 注册全部领域路由器（务必位于 SPA 兜底路由之前）
app.include_router(system.router)
app.include_router(ingest.router)
app.include_router(batches.router)
app.include_router(reconcile.router)
app.include_router(reports.router)
app.include_router(rules_config.router)

# 单端口合体托管：若已构建 web/dist，由 FastAPI 直接提供现代 React 工作台
_WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"
if (_WEB_DIST_DIR / "assets").is_dir():
    app.mount(
        "/assets",
        StaticFiles(directory=str(_WEB_DIST_DIR / "assets")),
        name="web-assets",
    )


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str):
    if full_path.startswith(("api/", "docs", "redoc", "openapi.json", "health")):
        raise HTTPException(status_code=404, detail="Not Found")
    index_file = _WEB_DIST_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=404,
            detail="前端静态资源尚未构建，请先运行 npm run build",
        )
    candidate = (_WEB_DIST_DIR / full_path).resolve()
    if (
        full_path
        and candidate.is_file()
        and _WEB_DIST_DIR.resolve() in candidate.parents
    ):
        return FileResponse(str(candidate))
    return FileResponse(str(index_file))
