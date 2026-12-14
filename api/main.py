"""FastAPI 应用实例：中间件 + 全局异常处理 + 路由聚合。

启动：uvicorn api.main:app --reload
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.handlers import register_exception_handlers
from api.routes import admin, analytics, health, practice, sales, teaching
from contexts.admin_console.interface.dependencies import (
    recover_interrupted_kb_documents,
)
from contexts.sales_assistant.interface.dependencies import sales_lifespan
from shared.infrastructure.config import get_settings
from shared.infrastructure.llm.factory import close_llm_cache
from shared.infrastructure.observability.logging import configure_logging, get_logger
from shared.infrastructure.observability.tracing import TraceIdMiddleware

logger = get_logger(__name__)

APP_VERSION = "0.1.0"
APP_DESCRIPTION = "码帮智 · 教育智能体平台 —— 后端服务（组长维护 shared/ + api/）"


def _inline_worker_enabled(env: str) -> bool:
    """内联 Worker 只允许 dev 环境；生产/测试必须使用独立 Worker 进程。"""
    value = os.getenv("PRACTICE_WORKER_INLINE", "").strip().lower()
    if env.strip().lower() != "dev":
        if value in {"1", "true", "yes", "on"}:
            logger.warning("event=practice_worker_inline_ignored", env=env)
        return False
    if value:
        return value in {"1", "true", "yes", "on"}
    return True


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[dict]:
    """应用生命周期：启动时自愈被打断的资料入库，关闭时停止内置 Worker 并释放 LLM 连接池。"""
    recover_interrupted_kb_documents()
    settings = get_settings()
    stop = Event()
    worker: Thread | None = None
    testing = "pytest" in sys.modules or bool(os.getenv("PYTEST_CURRENT_TEST"))
    if not testing and _inline_worker_enabled(settings.app_env):
        from api.practice_worker import run_worker

        worker = Thread(target=run_worker, args=(stop,), daemon=True, name="practice-worker")
        worker.start()
        logger.info("event=practice_worker_inline_started")
    try:
        async with sales_lifespan(app) as state:
            yield state
    finally:
        stop.set()
        if worker is not None:
            worker.join(timeout=5)
        close_llm_cache()
        logger.info("event=app_shutdown")


def create_app() -> FastAPI:
    """创建并配置 FastAPI 应用。"""
    settings = get_settings()
    configure_logging("DEBUG" if settings.debug else "INFO")

    app = FastAPI(
        title=settings.app_name,
        version=APP_VERSION,
        description=APP_DESCRIPTION,
        docs_url="/docs",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # 中间件：trace_id 必须在最外层，保证响应头一定带 X-Trace-Id
    app.add_middleware(TraceIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id"],
    )

    register_exception_handlers(app)

    prefix = settings.api_prefix
    app.include_router(health.router, prefix=prefix)
    # ---- 领域路由聚合位：各 owner 提交后由组长在此聚合 ----
    app.include_router(sales.router, prefix=f"{prefix}/sales")
    app.include_router(teaching.router, prefix=f"{prefix}/teaching")
    app.include_router(practice.router, prefix=f"{prefix}/practice")
    app.include_router(analytics.router, prefix=f"{prefix}/analytics")
    # D-18：后台管理（两个资料库管理 + 已确认的运维模块）
    app.include_router(admin.router, prefix=f"{prefix}/admin")

    @app.get("/", include_in_schema=False)
    def root() -> dict:
        """根路径：给出一条可用性提示。"""
        return {
            "code": 0,
            "message": "ok",
            "data": {
                "service": settings.app_name,
                "version": APP_VERSION,
                "docs": "/docs",
                "health": f"{prefix}/health",
            },
            "traceId": "",
        }

    logger.info("event=app_created", env=settings.app_env, llm_provider=settings.llm_provider)
    return app


app = create_app()
