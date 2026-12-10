"""数据库会话管理：MySQL 8。

- get_engine()：按 URL 建引擎（连接池预检 + 定时回收，防 MySQL wait_timeout 断连）
- get_session_factory()：会话工厂
- get_session()：FastAPI 依赖注入用的会话生成器
- init_db()：本地开发用建表（生产走 Alembic 迁移）

口径：**只支持 MySQL**。URL 不是 mysql:// 开头时直接报错，不做静默降级。
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from shared.infrastructure.config import get_settings
from shared.infrastructure.db.base import Base


def _engine_kwargs() -> dict:
    """MySQL 引擎参数。

    pool_pre_ping：MySQL 默认 8 小时 wait_timeout 会断连，用前先探活；
    pool_recycle：连接存活时间略短于服务端超时，避免拿到已失效连接。
    """
    settings = get_settings()
    return {
        "echo": settings.sql_echo,
        "pool_pre_ping": True,
        "pool_recycle": settings.db_pool_recycle,
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout,
        "future": True,
    }


def _assert_mysql_url(url: str) -> None:
    """连接串必须是 MySQL，否则早失败（错误信息要能一眼看懂怎么改）。"""
    if not url.startswith("mysql"):
        raise RuntimeError(
            "本项目只支持 MySQL 8，收到非 MySQL 连接串。"
            "请把 DATABASE_URL 设为 mysql+pymysql://user:password@host:3306/db?charset=utf8mb4"
            f"（当前值：{url.split('://', 1)[0]}://...）"
        )


@lru_cache(maxsize=8)
def _cached_engine(url: str) -> Engine:
    _assert_mysql_url(url)
    return create_engine(url, **_engine_kwargs())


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
