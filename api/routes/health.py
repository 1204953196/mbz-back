"""健康检查：GET /api/v1/health。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from api.dependencies import get_session
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["health"])


@router.get("/health", summary="健康检查")
def health(settings: Settings = Depends(get_settings)) -> dict:
    """返回服务状态。"""
    return ok(
        {
            "status": "ok",
            "service": settings.app_name,
            "env": settings.app_env,
            "llmProvider": settings.llm_provider,
            "time": datetime.now(timezone.utc).isoformat(),
        }
    ).to_payload()


@router.get("/health/db", summary="数据库连通性检查")
def health_db(session: Session = Depends(get_session)) -> dict:
    """检查数据库连通性。"""
    session.execute(text("SELECT 1"))
    return ok({"status": "ok", "database": "up"}).to_payload()
