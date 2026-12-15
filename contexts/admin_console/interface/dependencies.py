"""后台管理的依赖装配。

进程内单例（令牌、任务表、线程池、检索缓存）必须跨请求共享，
否则每次请求都认不出旧令牌、任务进度也会丢。
"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Header
from sqlalchemy.exc import SQLAlchemyError

from contexts.admin_console.application.auth_service import AdminAuthService
from contexts.admin_console.application.conversation_service import ConversationService
from contexts.admin_console.application.kb_service import KnowledgeBaseService
from contexts.admin_console.application.lead_service import LeadService
from contexts.admin_console.application.user_service import AdminUserService
from contexts.admin_console.domain.models import AdminIdentity
from contexts.admin_console.infrastructure.index_builder import LocalIndexBuilder
from contexts.admin_console.infrastructure.milvus_index_builder import MilvusIndexBuilder
from contexts.admin_console.infrastructure.parser import LocalDocumentParser
from contexts.admin_console.infrastructure.passwords import Pbkdf2PasswordHasher
from contexts.admin_console.infrastructure.repositories import (
    SqlAdminUserRepository,
    SqlAuditRepository,
    SqlChunkRepository,
    SqlConversationRepository,
    SqlDocumentRepository,
    SqlIndexVersionRepository,
    SqlLeadRepository,
    SqlRetrievalSettingRepository,
)
from contexts.admin_console.infrastructure.storage import LocalFileStorage
from contexts.admin_console.infrastructure.tasks import InMemoryTaskRegistry, ThreadBackgroundRunner
from contexts.admin_console.infrastructure.tokens import InMemoryTokenStore
from shared.common.exception.base import ForbiddenException
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.embedder import get_embedder
from shared.infrastructure.retrieval.factory import build_kb_retrieval
from shared.infrastructure.retrieval.kb_port import KbRetrievalPort

logger = get_logger(__name__)

# --- 进程内单例 ---
_token_store = InMemoryTokenStore()
_task_registry = InMemoryTaskRegistry()
_runner = ThreadBackgroundRunner(max_workers=2)
_password_hasher = Pbkdf2PasswordHasher()
_parser = LocalDocumentParser()

_search_store: KbRetrievalPort | None = None
_search_lock = threading.Lock()


def get_kb_search() -> KbRetrievalPort:
    """按集合 + active 版本加载的检索器（进程内单例，版本切换自动重载）。

    底座由配置 KB_VECTOR_STORE 决定：默认本地 .npy，配成 milvus 时走向量库。
    后台建库与线上检索必须走同一个底座，否则会出现「写进向量库、读的还是本地文件」。
    """
    global _search_store
    if _search_store is None:
        with _search_lock:
            if _search_store is None:
                settings = get_settings()
                _search_store = build_kb_retrieval(
                    session_factory=get_session_factory(),
                    index_root=settings.kb_index_root,
                )
    return _search_store


@lru_cache(maxsize=1)
def get_file_storage() -> LocalFileStorage:
    """上传文件存储（进程内单例；根目录按配置解析，不随工作目录漂移）。"""
    return LocalFileStorage()


@lru_cache(maxsize=1)
def get_index_builder():
    """向量索引构建器（进程内单例；根目录按配置 kb_index_root 解析）。

    与检索底座同源：KB_VECTOR_STORE=milvus 时向量写进向量库，
    否则写本地 embeddings.npy。两者对外字段口径一致。
    """
    settings = get_settings()
    if str(settings.kb_vector_store).strip().lower() == "milvus":
        return MilvusIndexBuilder(
            index_root=settings.kb_index_root,
            uri=settings.milvus_uri or None,
            token=settings.milvus_token or None,
            timeout=float(settings.milvus_timeout),
        )
    return LocalIndexBuilder()


def get_embedder_instance():
    """embedding 模型（进程内单例；不可用时抛 EmbeddingUnavailableError）。"""
    return get_embedder()


def get_kb_service() -> KnowledgeBaseService:
    """资料库用例。"""
    factory = get_session_factory()
    settings = get_settings()
    return KnowledgeBaseService(
        documents=SqlDocumentRepository(factory),
        chunks=SqlChunkRepository(factory),
        versions=SqlIndexVersionRepository(factory),
        settings=SqlRetrievalSettingRepository(factory),
        audits=SqlAuditRepository(factory),
        users=SqlAdminUserRepository(factory),
        storage=get_file_storage(),
        parser=_parser,
        embedder_factory=get_embedder_instance,
        index_builder=get_index_builder(),
        tasks=_task_registry,
        runner=_runner,
        search=get_kb_search(),
        chunk_max_chars=settings.kb_chunk_max_chars,
        chunk_overlap_chars=settings.kb_chunk_overlap_chars,
        max_file_size=settings.kb_max_file_size,
    )


def get_conversation_service() -> ConversationService:
    """会话管理用例（营销 + 助教，D-17 分表）。"""
    factory = get_session_factory()
    return ConversationService(
        conversations=SqlConversationRepository(factory),
        audits=SqlAuditRepository(factory),
    )


def get_lead_service() -> LeadService:
    """营销线索只读用例（D-18 M9）。"""
    factory = get_session_factory()
    return LeadService(leads=SqlLeadRepository(factory))


def recover_interrupted_kb_documents() -> list[str]:
    """启动自愈：把上次重启打断的资料重新排队（失败只留痕，不挡服务启动）。

    数据库还没起来时（SQLAlchemyError）只记 ERROR 日志并返回空列表；
    其它异常照常抛出，让启动失败暴露出来，不静默吞。
    """
    try:
        recovered = get_kb_service().recover_interrupted_documents()
    except SQLAlchemyError as exc:
        logger.error("event=kb_recovery_failed", error_type=type(exc).__name__)
        return []
    if recovered:
        logger.info("event=kb_interrupted_documents_recovered", count=len(recovered))
    return recovered


def get_auth_service() -> AdminAuthService:
    """后台鉴权用例。"""
    factory = get_session_factory()
    settings = get_settings()
    return AdminAuthService(
        users=SqlAdminUserRepository(factory),
        audits=SqlAuditRepository(factory),
        tokens=_token_store,
        hasher=_password_hasher,
        token_ttl_seconds=settings.admin_token_ttl_seconds,
    )


def get_user_service() -> AdminUserService:
    """后台账号管理用例。"""
    factory = get_session_factory()
    return AdminUserService(
        users=SqlAdminUserRepository(factory),
        audits=SqlAuditRepository(factory),
        hasher=_password_hasher,
    )


def current_admin(
    x_admin_token: Annotated[str, Header(alias="X-Admin-Token")] = "",
) -> AdminIdentity:
    """按 X-Admin-Token 解析当前管理员；未登录 / 令牌失效抛 401。"""
    return get_auth_service().identity(x_admin_token)


def ensure_permission(identity: AdminIdentity, *permissions: str) -> None:
    """后端权限兜底：前端只做菜单可见性，真正的判断在这里。"""
    if not permissions:
        return
    if any(item in identity.permissions for item in permissions):
        return
    raise ForbiddenException("没有该操作的权限")


AdminIdentityDep = Annotated[AdminIdentity, Depends(current_admin)]
