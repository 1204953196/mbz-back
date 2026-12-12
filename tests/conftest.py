"""pytest 全局夹具。

测试不依赖网络、不依赖真实 LLM、不依赖外部课程系统（01 文档 §9）。

数据库口径：**真实 MySQL 8**，与生产同构（不用 SQLite 替身）。
MySQL 走**本机原生服务部署**（不进 Docker），跑测试前先确保它在跑：

    Get-Service MySQL80        # 查看状态
    Start-Service MySQL80      # 未启动时启动

测试库名固定为 mbz_test（可在 TEST_DATABASE_URL 里改），与开发库物理隔离。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

#: 仓库根目录（.env 所在处）
ROOT = Path(__file__).resolve().parents[1]

#: 没配 DATABASE_URL 时的兜底：本机原生 MySQL（127.0.0.1:3306）
DEFAULT_TEST_URL = "mysql+pymysql://mbz:mbzpass@127.0.0.1:3306/mbz_test?charset=utf8mb4"

#: 建测试库时尝试的管理员账号（本机 MySQL 的 root；口令优先取 .env 的 MYSQL_ROOT_PASSWORD）
ROOT_USER = "root"
ROOT_PASSWORD_DEFAULT = "root"


def _env_file_value(key: str) -> str | None:
    """从仓库根的 .env 里读一个键的值。

    conftest 跑在 pydantic-settings 之前，拿不到 Settings 里的值，
    所以这里直接读 .env 文本（只读不写，不打印敏感值）。
    """
    env_path = ROOT / ".env"
    if not env_path.exists():
        return None
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        if name.strip().upper() == key.upper():
            return value.strip()
    return None


def _derive_test_url() -> str:
    """测试库 URL。

    优先级：TEST_DATABASE_URL > DATABASE_URL（同服务器、库名换 mbz_test）> 默认值。
    """
    explicit = os.getenv("TEST_DATABASE_URL")
    if explicit:
        return explicit

    base = os.getenv("DATABASE_URL")
    if base:
        parts = urlsplit(base)
        if parts.path.strip("/"):
            return urlunsplit(
                (parts.scheme, parts.netloc, "/mbz_test", parts.query, parts.fragment)
            )

    return DEFAULT_TEST_URL


def _server_url(url: str, user: str | None = None, password: str | None = None) -> str:
    """拼一个"服务器级"连接串（不带库名），可指定账号。"""
    parts = urlsplit(url)
    host = parts.hostname or "127.0.0.1"
    port = f":{parts.port}" if parts.port else ""
    auth = ""
    if user:
        auth = quote_plus(user)
        if password:
            auth += ":" + quote_plus(password)
        auth += "@"
    return urlunsplit((parts.scheme, f"{auth}{host}{port}", "", parts.query, parts.fragment))


def _ensure_database(url: str) -> None:
    """MySQL 不会自动建库，先把库建出来。

    应用账号通常只对自己的业务库有权限，建测试库要靠高权限账号。
    依次尝试：应用账号 -> root（MYSQL_ROOT_PASSWORD）-> root（空口令）。
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import OperationalError

    parts = urlsplit(url)
    db_name = parts.path.lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name):
        raise ValueError(f"非法的库名：{db_name!r}")

    root_password = (
        os.getenv("MYSQL_ROOT_PASSWORD")
        or _env_file_value("MYSQL_ROOT_PASSWORD")
        or ROOT_PASSWORD_DEFAULT
    )
    app_user = parts.username or ""
    # 依次尝试：应用账号（托管库可能直接给了 CREATE 权限）-> root -> root 空口令
    attempts = [
        (app_user, parts.password or ""),
        (ROOT_USER, root_password),
        (ROOT_USER, ""),
    ]

    last_error: Exception | None = None
    for user, password in attempts:
        candidate = _server_url(url, user, password)
        engine = create_engine(candidate, future=True, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                conn.execute(
                    text(
                        f"CREATE DATABASE IF NOT EXISTS `{db_name}` "
                        "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                    )
                )
                # 建库不自动授权：用高权限账号建库时，必须补一条给应用账号
                if user and app_user and user != app_user:
                    conn.execute(
                        text(f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO '{app_user}'@'%'")
                    )
                    conn.execute(text("FLUSH PRIVILEGES"))
                conn.commit()
            return
        except OperationalError as exc:
            last_error = exc
        finally:
            engine.dispose()

    raise RuntimeError(
        f"无法准备测试库 {db_name}：{last_error}\n"
        "建测试库需要高权限账号，三选一：\n"
        "  1) 用 root 手工建库并授权：\n"
        "     CREATE DATABASE mbz_test DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
        "     GRANT ALL PRIVILEGES ON mbz_test.* TO 'mbz'@'%';\n"
        "  2) 在 .env / 环境变量里给 MYSQL_ROOT_PASSWORD（本机 MySQL 的 root 口令）；\n"
        "  3) 直接用现成的库：TEST_DATABASE_URL=mysql+pymysql://...@host:3306/你的库?charset=utf8mb4"
    ) from last_error


# 必须在导入 app / settings 之前设置，保证测试连的是测试库
os.environ["DATABASE_URL"] = _derive_test_url()
os.environ["LLM_PROVIDER"] = "fake"
os.environ["APP_ENV"] = "test"
os.environ.setdefault("DEBUG", "false")

import pytest  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from shared.infrastructure.config import get_settings  # noqa: E402
from shared.infrastructure.db.base import Base  # noqa: E402
from shared.infrastructure.db.session import reset_engine_cache  # noqa: E402

get_settings.cache_clear()


def pytest_configure(config):  # noqa: D103
    import shared.infrastructure.db.models  # noqa: F401  —— 注册 13 张表

    reset_engine_cache()


@pytest.fixture
def team_app_factory():
    """在集成测试中按需创建包含所有领域路由的团队应用。"""
    from api.main import create_app

    return create_app


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """本次测试使用的库连接串。"""
    return get_settings().database_url


@pytest.fixture(scope="session")
def engine(test_database_url: str):
    """测试用 MySQL 引擎（真实 MySQL 8）。"""
    import shared.infrastructure.db.models  # noqa: F401

    _ensure_database(test_database_url)
    eng = create_engine(
        test_database_url,
        future=True,
        pool_pre_ping=True,
        pool_recycle=3600,
    )
    Base.metadata.drop_all(bind=eng)
    Base.metadata.create_all(bind=eng)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session", autouse=True)
def _schema_ready(engine):
    """会话开始就建好库表：让不依赖 db_session 的用例也能访问数据库。"""
    return engine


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
