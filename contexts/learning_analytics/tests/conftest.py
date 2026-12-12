"""学情模块独立 MySQL 测试夹具。

项目根目录的 tests/conftest.py 只作用于根 tests 目录，不会自动作用于各
context 自己的 tests 目录。因此学情仓储测试在这里建立专属夹具。

测试库由 TEST_DATABASE_URL 显式提供，默认不把数据库密码写入代码。
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from shared.infrastructure.db.base import Base
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.db.models.videos import Video

#: 学情查询实际依赖的表。只重建这些表，避免影响测试库中的其他业务表。
DEFAULT_TEST_DATABASE_URL = (
    "mysql+pymysql://mbz:mbzpass@127.0.0.1:3306/mysql_test?charset=utf8mb4"
)

TABLES = [
    Student.__table__,
    StudentCourse.__table__,
    Video.__table__,
    Chapter.__table__,
    StudentVideoProgress.__table__,
    PracticeSession.__table__,
    PracticeQuestion.__table__,
    PracticeAnswer.__table__,
    TeachingMessage.__table__,
]


@pytest.fixture(scope="session")
def engine():
    """连接 mysql_test 并创建学情测试所需表。

    TEST_DATABASE_URL 必须在执行 pytest 时提供，例如数据库名 mysql_test。
    测试开始和结束都会只删除上述表，不操作开发库。
    """
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)

    test_engine = create_engine(url, future=True, pool_pre_ping=True)
    Base.metadata.drop_all(bind=test_engine, tables=TABLES)
    Base.metadata.create_all(bind=test_engine, tables=TABLES)
    try:
        yield test_engine
    finally:
        Base.metadata.drop_all(bind=test_engine, tables=TABLES)
        test_engine.dispose()


@pytest.fixture()
def db_session(engine) -> Iterator[Session]:
    """每个测试独立 Session，结束统一回滚，避免用例互相污染。"""
    factory = sessionmaker(
        bind=engine,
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
