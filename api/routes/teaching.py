"""teaching 域路由（组员3 实现，组长聚合）。

冻结契约：POST /api/v1/teaching/ask
调试用（不入 OpenAPI，仅非生产环境）：GET /console、GET /console/status、POST /console/probe
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.contracts.teaching import TeachingAskRequest
from api.dependencies import get_llm, get_session, get_settings_dep
from contexts.teaching_assistant.application.ask import AnswerQuestionUseCase
from contexts.teaching_assistant.domain.constants import (
    DEFAULT_TOP_K,
    FALLBACK_SCORE_THRESHOLD,
    VECTOR_COLLECTION_NAME,
    VECTOR_SCORE_THRESHOLD,
)
from contexts.teaching_assistant.infrastructure.pdf_ingest import DEFAULT_INDEX_DIR
from contexts.teaching_assistant.infrastructure.repository import SqlAlchemyConversationRepository
from contexts.teaching_assistant.infrastructure.vector_retrieval import (
    UnavailableRetrieval,
    get_vector_retrieval,
)
from contexts.teaching_assistant.interface.presenter import to_payload
from shared.common.exception.base import NotFoundException
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.retrieval.port import RetrievalPort
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["teaching"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员3（teaching_assistant）"

#: PDF 课件向量索引的集合名
COLLECTION = VECTOR_COLLECTION_NAME

#: 调试台页面（随模块分发，无需额外前端工程）
CONSOLE_HTML = (
    Path(__file__).resolve().parents[2]
    / "contexts"
    / "teaching_assistant"
    / "interface"
    / "console.html"
)

#: 这些环境下关闭调试台
CONSOLE_DISABLED_ENVS = {"prod", "production"}


def get_retrieval_dep() -> RetrievalPort:
    """注入 PDF 向量检索；索引不可用时返回显式空检索（固定兜底，不换语料）。"""
    return get_vector_retrieval()


def _run_ask(
    request: TeachingAskRequest,
    *,
    session: Session,
    llm: LLMPort,
    retrieval: RetrievalPort,
    settings: Settings,
    threshold: float | None = None,
    top_k: int | None = None,
    fallback_threshold: float | None = FALLBACK_SCORE_THRESHOLD,
) -> tuple[dict, AnswerQuestionUseCase]:
    """执行答疑用例（契约接口与调试台共用同一套编排）。"""
    use_case = AnswerQuestionUseCase(
        llm=llm,
        retrieval=retrieval,
        repository=SqlAlchemyConversationRepository(session),
        collection=COLLECTION,
        top_k=top_k or DEFAULT_TOP_K,
        threshold=(
            threshold
            if threshold is not None
            else max(settings.retrieval_threshold, VECTOR_SCORE_THRESHOLD)
        ),
        fallback_threshold=fallback_threshold,
    )
    result = use_case.execute(
        conversation_id=request.conversation_id,
        student_id=request.student_id,
        question=request.message,
    )
    return ok(to_payload(result)).to_payload(), use_case


@router.post("/ask", summary="课件答疑", response_model=None)
def ask(
    request: TeachingAskRequest,
    session: Session = Depends(get_session),
    llm: LLMPort = Depends(get_llm),
    retrieval: RetrievalPort = Depends(get_retrieval_dep),
    settings: Settings = Depends(get_settings_dep),
) -> dict:
    """基于 PDF 课件切片的 RAG 答疑（阈值固定 max(RETRIEVAL_THRESHOLD, 0.45)）。"""
    payload, _ = _run_ask(
        request,
        session=session,
        llm=llm,
        retrieval=retrieval,
        settings=settings,
    )
    return payload


@router.post("/console/ask", include_in_schema=False)
def console_ask(
    request: TeachingAskRequest,
    session: Session = Depends(get_session),
    llm: LLMPort = Depends(get_llm),
    retrieval: RetrievalPort = Depends(get_retrieval_dep),
    settings: Settings = Depends(get_settings_dep),
    threshold: float | None = Query(None, ge=0.0, le=1.0),
    top_k: int | None = Query(None, ge=1, le=20, alias="topK"),
    fallback_threshold: float | None = Query(
        FALLBACK_SCORE_THRESHOLD,
        ge=0.0,
        le=1.0,
        alias="fallbackThreshold",
    ),
) -> dict:
    """调试台口径的答疑：可临时覆盖阈值、topK 与二级阈值，并返回兜底原因。"""
    _ensure_console_enabled(settings)
    payload, use_case = _run_ask(
        request,
        session=session,
        llm=llm,
        retrieval=retrieval,
        settings=settings,
        threshold=threshold,
        top_k=top_k,
        fallback_threshold=fallback_threshold,
    )
    payload["debug"] = {
        "reason": use_case.last_reason,
        "retrievalPass": use_case.last_retrieval_pass,
        "retrievalQuery": use_case.last_retrieval_query,
        "historyCount": use_case.last_history_count,
        "threshold": (
            threshold if threshold is not None else max(settings.retrieval_threshold, VECTOR_SCORE_THRESHOLD)
        ),
        "fallbackThreshold": fallback_threshold,
        "topK": top_k or DEFAULT_TOP_K,
    }
    return payload


def _ensure_console_enabled(settings: Settings) -> None:
    """调试台只在非生产环境开放。"""
    if settings.app_env.strip().lower() in CONSOLE_DISABLED_ENVS:
        raise NotFoundException("调试台仅限非生产环境")


def _read_manifest() -> dict:
    """读取向量索引 manifest 的统计信息；缺失或损坏时返回 manifestPresent=False。"""
    empty = {
        "manifestPresent": False,
        "chunkCount": 0,
        "pageCount": 0,
        "pdfCount": 0,
        "builtAt": None,
        "embeddingModel": None,
    }
    path = DEFAULT_INDEX_DIR / "manifest.json"
    if not path.is_file():
        return empty
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    return {
        "manifestPresent": True,
        "chunkCount": int(data.get("chunk_count") or 0),
        "pageCount": int(data.get("page_count") or 0),
        "pdfCount": int(data.get("pdf_count") or 0),
        "builtAt": data.get("built_at"),
        "embeddingModel": data.get("model"),
    }


@router.get("/console", include_in_schema=False, response_class=HTMLResponse)
def console_page(settings: Settings = Depends(get_settings_dep)) -> HTMLResponse:
    """答疑调试台：状态条 + 对话 + 溯源面板（同源，无跨域问题）。"""
    _ensure_console_enabled(settings)
    return HTMLResponse(CONSOLE_HTML.read_text(encoding="utf-8"))


def _history_ready(session: Session) -> bool:
    """teaching_messages 是否可读写：决定多轮记忆与落库能否生效。"""
    try:
        session.execute(text("SELECT 1 FROM teaching_messages LIMIT 1"))
    except SQLAlchemyError:
        return False
    return True


@router.get("/console/status", include_in_schema=False)
def console_status(
    settings: Settings = Depends(get_settings_dep),
    session: Session = Depends(get_session),
) -> dict:
    """调试台顶部信息：provider / 模型 / 阈值 / 索引统计 / 会话表可用性。"""
    _ensure_console_enabled(settings)
    return ok(
        {
            "appEnv": settings.app_env,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "databaseUrl": settings.safe_database_url,
            "historyReady": _history_ready(session),
            "threshold": max(settings.retrieval_threshold, VECTOR_SCORE_THRESHOLD),
            "topK": DEFAULT_TOP_K,
            "collection": COLLECTION,
            "index": _read_manifest(),
        }
    ).to_payload()


@router.post("/console/probe", include_in_schema=False)
def console_probe(settings: Settings = Depends(get_settings_dep)) -> dict:
    """真实加载一次向量索引（顺带预热模型）；失败时返回 available=false 与原因。"""
    _ensure_console_enabled(settings)
    started = time.perf_counter()
    retrieval = get_vector_retrieval()
    if isinstance(retrieval, UnavailableRetrieval):
        # 上次加载失败会被 lru_cache 记住，探测时清一次缓存给它重试机会
        get_vector_retrieval.cache_clear()
        retrieval = get_vector_retrieval()
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    available = not isinstance(retrieval, UnavailableRetrieval)
    return ok(
        {
            "available": available,
            "reason": None if available else getattr(retrieval, "reason", "index_unavailable"),
            "chunkCount": _read_manifest()["chunkCount"],
            "elapsedMs": elapsed_ms,
        }
    ).to_payload()
