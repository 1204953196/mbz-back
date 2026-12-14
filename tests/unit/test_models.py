"""13 张表 ORM 模型单测（02 文档 §4，V1.2）。"""

from __future__ import annotations

from datetime import datetime

import shared.infrastructure.db.models  # noqa: F401  —— 注册全部模型
from shared.infrastructure.db.base import Base

EXPECTED_TABLES = {
    "chapters",
    "documents",
    "videos",
    "courses",
    "students",
    "student_courses",
    "student_video_progress",
    "leads",
    "practice_sessions",
    "practice_questions",
    "practice_answers",
    "question_pool",
    "sales_messages",
    "teaching_messages",
    "kb_documents",
    "kb_chunks",
    "kb_index_versions",
    "kb_retrieval_settings",
    "admin_users",
    "admin_audit_logs",
}


def test_metadata_contains_exactly_20_tables():
    """契约 V1.4：19 张 -> 20 张（新增候选题池表 question_pool）。"""
    tables = set(Base.metadata.tables)
    assert tables == EXPECTED_TABLES
    assert len(tables) == 20


def test_video_annotations_table_removed():
    """D-16：上游直接给出 courseDocument，锚点截取链路整体废弃。"""
    assert "video_annotations" not in Base.metadata.tables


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


def test_message_tables_use_created_at():
    """D-07：时间列统一 created_at（原 create_time）。"""
    for table_name in ("sales_messages", "teaching_messages"):
        columns = set(Base.metadata.tables[table_name].columns.keys())
        assert "created_at" in columns, table_name
        assert "create_time" not in columns, table_name


def test_lead_uses_channel_not_source():
    """D-09：线索渠道字段是 lead.channel。"""
    columns = set(Base.metadata.tables["leads"].columns.keys())
    assert "channel" in columns
    assert "source" not in columns


def test_sales_and_teaching_messages_are_split_tables():
    """D-17：营销与助教分表，表名即归属，因此两表都没有 source 列。"""
    assert "conversation_messages" not in Base.metadata.tables
    for table_name in ("sales_messages", "teaching_messages"):
        columns = set(Base.metadata.tables[table_name].columns.keys())
        assert "source" not in columns, table_name
        assert {"id", "conversation_id", "user_id", "role", "message", "sources"} <= columns


def test_json_columns_are_json_type():
    for table_name, column_name in [
        ("practice_sessions", "video_ids"),
        ("practice_questions", "content"),
        ("practice_questions", "reference_answer"),
        ("practice_answers", "answer_content"),
        ("sales_messages", "sources"),
        ("teaching_messages", "sources"),
    ]:
        column = Base.metadata.tables[table_name].columns[column_name]
        assert "JSON" in str(column.type).upper()


def test_video_columns_follow_upstream_shape():
    """D-14/D-15/D-16：videos 按上游既有接口形状。"""
    columns = set(Base.metadata.tables["videos"].columns.keys())
    assert "course_document" in columns
    assert "content_md" not in columns
    assert "mp4_url" not in columns
    assert {"course_id", "video_source_id", "video_original_name", "status",
            "progress", "is_free", "play_count", "size", "version",
            "doc_title", "doc_url", "updated_at"} <= columns


def test_external_ids_are_string_columns():
    """D-14：外部透传 ID 用字符串存（雪花 ID 19 位，不能用 number）。"""
    for table_name, column_name in [
        ("videos", "id"),
        ("videos", "course_id"),
        ("videos", "chapter_id"),
        ("chapters", "id"),
        ("chapters", "course_id"),
        ("courses", "id"),
    ]:
        column = Base.metadata.tables[table_name].columns[column_name]
        assert "VARCHAR" in str(column.type).upper(), f"{table_name}.{column_name} 应为字符串"


def test_video_duration_is_float_seconds():
    """D-15：时长是浮点秒 Numeric(10,3)。"""
    column = Base.metadata.tables["videos"].columns["duration_seconds"]
    assert "NUMERIC(10, 3)" in str(column.type).upper()


def test_chapters_has_course_id():
    """学情按课程聚合，章节必须挂课程。"""
    assert "course_id" in Base.metadata.tables["chapters"].columns


def test_long_text_columns_are_longtext():
    """MySQL 的 TEXT 上限 64KB，整章 Markdown 会超，长文本列统一 LONGTEXT。"""
    for table_name, column_name in [
        ("chapters", "content_md"),
        ("videos", "course_document"),
        ("videos", "summary"),
        ("sales_messages", "message"),
        ("teaching_messages", "message"),
    ]:
        column = Base.metadata.tables[table_name].columns[column_name]
        assert "LONGTEXT" in str(column.type).upper(), f"{table_name}.{column_name} 应为 LONGTEXT"


def test_lead_created_at_has_default():
    from shared.infrastructure.db.models import Lead

    column = Lead.__table__.columns["created_at"]
    assert column.default is not None
    assert isinstance(column.default.arg, type(datetime.utcnow)) or column.default.arg is not None
