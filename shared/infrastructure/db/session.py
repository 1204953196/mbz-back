"""数据库会话管理：SQLite / MySQL 按 URL 前缀自动切换。

- get_engine()：按 URL 建引擎（SQLite 需 check_same_thread=False）
- get_session_factory()：会话工厂
- get_session()：FastAPI 依赖注入用的会话生成器
- init_db()：本地开发用建表（生产走 Alembic 迁移）
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from shared.infrastructure.config import get_settings
from shared.infrastructure.db.base import Base


def _engine_kwargs(url: str) -> dict:
    """按数据库类型补充引擎参数。"""
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    if url.startswith("mysql"):
        return {"pool_pre_ping": True, "pool_recycle": 3600}
    return {}


@lru_cache(maxsize=8)
def _cached_engine(url: str) -> Engine:
    return create_engine(url, echo=False, future=True, **_engine_kwargs(url))


def get_engine(database_url: str | None = None) -> Engine:
    """获取引擎实例（按 URL 缓存）。"""
    url = database_url or get_settings().database_url
    return _cached_engine(url)


@lru_cache(maxsize=8)
def _cached_session_factory(url: str) -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(url), autoflush=False, expire_on_commit=False, future=True)


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """获取会话工厂。"""
    url = database_url or get_settings().database_url
    return _cached_session_factory(url)


def get_session(database_url: str | None = None) -> Iterator[Session]:
    """FastAPI 依赖注入：产出一个数据库会话，结束时关闭。"""
    factory = get_session_factory(database_url)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def init_db(database_url: str | None = None) -> None:
    """按 ORM 模型建表（本地开发/测试用；生产请走 Alembic）。

    注意：必须先导入 models，否则 metadata 为空，会静默建出 0 张表。
    """
    import shared.infrastructure.db.models  # noqa: F401  —— 注册 13 张表到 metadata

    engine = get_engine(database_url)
    Base.metadata.create_all(bind=engine)


def drop_db(database_url: str | None = None) -> None:
    """删除所有表（测试用）。"""
    import shared.infrastructure.db.models  # noqa: F401  —— 注册 13 张表到 metadata

    engine = get_engine(database_url)
    Base.metadata.drop_all(bind=engine)


def reset_engine_cache() -> None:
    """清空引擎 / 会话工厂缓存（测试切库时用）。"""
    _cached_engine.cache_clear()
    _cached_session_factory.cache_clear()
