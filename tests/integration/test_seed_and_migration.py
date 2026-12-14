"""种子数据与迁移集成测试。"""

from __future__ import annotations

from sqlalchemy import inspect

from scripts.seed_data import main, seed
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models import Course, Student
from shared.infrastructure.db.session import get_engine, reset_engine_cache


def test_seed_writes_expected_rows(db_session):
    """种子数据写入同步缓存表，且不写任何占位学员。"""
    counts = seed(db_session)
    assert counts["courses"] == 40
    assert "students" not in counts
    assert counts["videos"] == 2
    assert db_session.query(Course).count() == 40
    assert db_session.query(Student).count() == 0


def test_seed_main_creates_tables(monkeypatch, test_database_url):
    """脚本入口可跑通：建表 + 写种子数据（跑在测试库上）。"""
    monkeypatch.setenv("DATABASE_URL", test_database_url)
    get_settings.cache_clear()
    reset_engine_cache()
    try:
        assert main(["--reset"]) == 0
        engine = get_engine()
        tables = set(inspect(engine).get_table_names())
        assert {"courses", "students", "videos", "chapters", "documents"} <= tables
    finally:
        get_settings.cache_clear()
        reset_engine_cache()
