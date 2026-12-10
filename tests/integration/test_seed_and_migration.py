"""种子数据与迁移集成测试。"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect

from scripts.seed_data import main, seed
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models import Course, Student, Video
from shared.infrastructure.db.session import get_engine, get_session_factory, reset_engine_cache


def test_seed_writes_expected_rows(db_session):
    """种子数据写入同步缓存表。"""
    counts = seed(db_session)
    assert counts["courses"] == 2
    assert counts["students"] == 2
    assert counts["videos"] == 2
    assert db_session.query(Course).count() == 2
    assert db_session.query(Student).count() == 2


def test_seed_main_creates_database_file(tmp_path: Path, monkeypatch):
    """脚本入口可跑通并建库。"""
    db_path = tmp_path / "seed.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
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
