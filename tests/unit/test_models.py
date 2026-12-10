"""13 张表 ORM 模型单测（02 文档 §4）。"""

from __future__ import annotations

from datetime import datetime

import shared.infrastructure.db.models  # noqa: F401  —— 注册全部模型
from shared.infrastructure.db.base import Base

EXPECTED_TABLES = {
    "chapters",
    "documents",
    "videos",
    "video_annotations",
    "courses",
    "students",
    "student_courses",
    "student_video_progress",
    "leads",
    "practice_sessions",
    "practice_questions",
    "practice_answers",
    "conversation_messages",
}


def test_metadata_contains_exactly_13_tables():
    tables = set(Base.metadata.tables)
    assert tables == EXPECTED_TABLES
    assert len(tables) == 13


def test_table_names_are_snake_case_plural():
    for name in Base.metadata.tables:
        assert name == name.lower()
        assert " " not in name


def test_every_table_has_created_at():
    for name, table in Base.metadata.tables.items():
        assert "created_at" in table.columns, f"{name} 缺少 created_at"


def test_practice_session_columns_match_contract():
    columns = set(Base.metadata.tables["practice_sessions"].columns.keys())
    expected = {
        "id", "student_id", "course_id", "course_title", "chapter_id", "session_type",
        "video_ids", "question_count", "correct_count", "total_score", "full_score",
        "started_at", "submitted_at", "status", "created_at", "updated_at",
    }
    assert expected.issubset(columns)


def test_conversation_message_uses_created_at():
    """D-07：时间列统一 created_at（原 create_time）。"""
    columns = set(Base.metadata.tables["conversation_messages"].columns.keys())
    assert "created_at" in columns
    assert "create_time" not in columns


def test_lead_uses_channel_not_source():
    """D-09：线索渠道字段是 lead.channel。"""
    columns = set(Base.metadata.tables["leads"].columns.keys())
    assert "channel" in columns
    assert "source" not in columns


def test_json_columns_are_json_type():
    for table_name, column_name in [
        ("practice_sessions", "video_ids"),
        ("practice_questions", "content"),
        ("practice_questions", "reference_answer"),
        ("practice_answers", "answer_content"),
        ("conversation_messages", "sources"),
    ]:
        column = Base.metadata.tables[table_name].columns[column_name]
        assert "JSON" in str(column.type).upper()


def test_lead_created_at_has_default():
    from shared.infrastructure.db.models import Lead

    column = Lead.__table__.columns["created_at"]
    assert column.default is not None
    assert isinstance(column.default.arg, type(datetime.utcnow)) or column.default.arg is not None
