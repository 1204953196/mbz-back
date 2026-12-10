"""pytest 全局夹具。

测试不依赖网络、不依赖真实 LLM、不依赖外部课程系统（01 文档 §9）。
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile

# 必须在导入 app / settings 之前设置，保证测试用独立数据库
_TEST_DB = Path(tempfile.gettempdir()) / "mbz_pytest.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB.as_posix()}"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["APP_ENV"] = "test"
os.environ.setdefault("DEBUG", "false")

import pytest  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from shared.infrastructure.config import get_settings  # noqa: E402
from shared.infrastructure.db.base import Base  # noqa: E402
from shared.infrastructure.db.session import get_engine, get_session_factory, reset_engine_cache  # noqa: E402

get_settings.cache_clear()


def pytest_configure(config):  # noqa: D103
    import shared.infrastructure.db.models  # noqa: F401  —— 注册 13 张表

    reset_engine_cache()


@pytest.fixture(scope="session")
def engine():
    """测试用内存 SQLite 引擎。"""
    from sqlalchemy import create_engine

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, future=True)
    Base.metadata.create_all(bind=eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db_session(engine) -> Session:
    """每个用例一个独立会话（回滚隔离）。"""
    factory = sessionmaker_factory(engine)
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


def sessionmaker_factory(engine):
    """构造绑定到指定引擎的 sessionmaker。"""
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
