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
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.kb_index import KbIndexStore
from shared.infrastructure.retrieval.kb_settings import load_kb_settings
from shared.infrastructure.retrieval.port import RetrievalPort
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["teaching"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员3（teaching_assistant）"

#: 助教知识库的检索集合（D-19：集合名统一到 teaching_kb）
COLLECTION = "teaching_kb"

logger = get_logger(__name__)

#: 进程内单例：按 active 版本加载索引，版本切换自动重载
_kb_retrieval: KbIndexStore | None = None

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


def get_kb_retrieval_dep() -> KbIndexStore:
    """知识库检索（按 teaching_kb + active 版本，D-19）。"""
    global _kb_retrieval
    if _kb_retrieval is None:
        settings = get_settings()
        _kb_retrieval = KbIndexStore(
            session_factory=get_session_factory(),
            index_root=settings.kb_index_root,
        )
    return _kb_retrieval


def _effective_config() -> tuple[float, int]:
    """阈值 / topK：知识库配置优先，缺配置用各库默认。

    口径与后台资料库页面**完全一致**（shared 的 kb_settings 单一来源）：
    后台改完读时生效，页面显示的就是线上实际用的阈值。

    旧实现分成两套默认值（页面 0.35 / 线上 0.45），后台改阈值看不出效果，
    这里统一为「有配置行用行值，没有用每库默认」。
    """
    return load_kb_settings(get_session_factory(), "teaching")


def get_retrieval_dep() -> RetrievalPort:
    """知识库检索：优先用后台发布的 teaching_kb 索引（D-19 单一集合口径）。

    课程语料已由 scripts/import_teaching_corpus.py 迁进 teaching_kb，
    发布后台版本后课程资料不会消失；teaching_kb 还没有生效版本时
    （新环境还没迁库），显式打 ERROR 日志后回落到既有 PDF 索引续命，
    日志里直接给出迁库命令，不做无声降级。
    """
    retrieval = get_kb_retrieval_dep()
    if retrieval.active_version_no("teaching") is not None:
        return retrieval
    logger.error(
        "event=kb_legacy_index_fallback",
        collection=COLLECTION,
        hint="teaching_kb 尚无生效版本，暂用既有 PDF 索引；"
        "请执行 scripts/import_teaching_corpus.py 把课程语料迁入资料库",
    )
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
    effective_threshold, effective_top_k = _effective_config()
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


def _kb_status() -> dict:
    """助教库（teaching_kb）当前生效版本的信息。

    助教的检索源已统一到 teaching_kb（D-19），调试台要显示**实际在用的那个索引**，
    否则排查「为什么没命中」时会盯着已经不再生效的旧 PDF 索引。
    """
    empty = {
        "activeVersionNo": None,
        "chunkCount": 0,
        "docCount": 0,
        "modelName": None,
        "builtAt": None,
    }
    try:
        version = get_kb_retrieval_dep().active_version("teaching")
    except SQLAlchemyError as exc:
        logger.error("event=kb_version_resolve_failed", error_type=type(exc).__name__)
        return empty
    if version is None:
        return empty
    return {
        "activeVersionNo": version.get("versionNo"),
        "chunkCount": version.get("chunkCount"),
        "docCount": version.get("docCount"),
        "modelName": version.get("modelName"),
        "builtAt": version.get("builtAt"),
    }


def _probe_kb_index() -> dict:
    """探测助教库索引是否可用（真实加载一次，顺带预热模型）。"""
    index = get_kb_retrieval_dep().load_index("teaching")
    if index is None:
        return {
            "available": False,
            "reason": "index_unavailable",
            "activeVersionNo": None,
            "chunkCount": 0,
        }
    return {
        "available": True,
        "reason": None,
        "activeVersionNo": index.version_no,
        "chunkCount": len(index.chunks),
    }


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
    effective_threshold, effective_top_k = _effective_config()
    return ok(
        {
            "appEnv": settings.app_env,
            "provider": settings.llm_provider,
            "model": settings.llm_model,
            "databaseUrl": settings.safe_database_url,
            "historyReady": _history_ready(session),
            "threshold": effective_threshold,
            "topK": effective_top_k,
            "collection": COLLECTION,
            "index": _read_manifest(),
            # 实际在用的检索源（teaching_kb + active 版本）
            "kb": _kb_status(),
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
            # 助教实际检索源的状态（后台发布的 teaching_kb）
            "kb": _probe_kb_index(),
        }
    ).to_payload()
