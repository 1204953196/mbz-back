"""依赖注入：get_session / get_llm / get_memory / get_retrieval。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy.orm import Session

from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.db.session import get_session as _get_session
from shared.infrastructure.llm.factory import get_llm as _get_llm
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.memory.in_memory import InMemoryStore
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl
from shared.infrastructure.retrieval.port import RetrievalPort

#: 进程内默认记忆存储（单机演示用；多进程部署需换 Redis 实现，接口不变）
_memory_store = InMemoryStore()

#: 进程内默认检索实现（本地离线；Milvus 为可选增强）
_retrieval_impl = LocalRetrievalImpl()


def get_settings_dep() -> Settings:
    """注入应用配置。"""
    return get_settings()


def get_session() -> Iterator[Session]:
    """注入数据库会话（来自 shared.infrastructure.db.session）。"""
    yield from _get_session()


def get_llm() -> LLMPort:
    """注入 LLM 实现（按配置分派 fake / deepseek）。"""
    return _get_llm()


def get_memory() -> InMemoryStore:
    """注入记忆存储。"""
    return _memory_store


def get_retrieval() -> RetrievalPort:
    """注入检索实现。"""
    return _retrieval_impl
