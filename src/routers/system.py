"""系统状态与健康检查路由。"""

from __future__ import annotations

from fastapi import APIRouter

from src import APP_VERSION
from src.schemas import HealthResponse

router = APIRouter(tags=["系统"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """健康检查：返回服务状态与版本号。"""
    return HealthResponse(status="ok", version=APP_VERSION)
