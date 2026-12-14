"""学情模块 MySQL 测试夹具。

直接复用仓库根 `tests/conftest.py` 的 MySQL 引擎（统一测试库 `mbz_test`，
连接串由 `TEST_DATABASE_URL` / `DATABASE_URL` / `.env` 推导），不再自建连接串。
这样数据库口令不会写进代码，也不会出现与项目约定不一致的库名。
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import _derive_test_url
from tests.conftest import engine as mysql_test_engine  # noqa: F401  (pytest fixture)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """本次测试用的库连接串，必须是 MySQL 测试库。

    根夹具的 `engine` 依赖同名 fixture；这里本地声明一次，既补齐依赖，
    又在建表前拦住指向开发库的连接。
    """
    url = _derive_test_url()
    target = make_url(url)
    database = target.database or ""
    if target.get_backend_name() != "mysql" or "test" not in database:
        pytest.fail(
            f"学情数据库测试仅允许使用 MySQL 测试库（当前 {target.get_backend_name()}:{database}），"
            "请检查 TEST_DATABASE_URL"
        )
    return url


@pytest.fixture()
def db_session(mysql_test_engine) -> Iterator[Session]:  # noqa: F811  (pytest 注入根夹具)
    """每个测试独立 Session，结束统一回滚，避免用例互相污染。

    表由根夹具在会话开始时按 Base.metadata 重建，这里只负责开箱与回滚。
    """
    factory = sessionmaker(
        bind=mysql_test_engine,
        autoflush=False,
        expire_on_commit=False,
        future=True,
    )
    session = factory()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
