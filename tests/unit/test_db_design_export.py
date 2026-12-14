"""数据库设计导出物单测：防漂移守卫。

导出物（docs/ddl/* 与 docs/数据库设计.md）由 scripts/export_db_design.py 从 ORM 元数据生成。
本测试重新生成一遍并与仓库中的文件逐字节比对，保证：
- 改了 ORM 模型却忘记重新导出 -> 测试失败（PR 必过）
- 有人手工改了导出物 -> 测试失败
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def exporter():
    """导入导出脚本（会 import ORM，保证元数据已注册）。"""
    import sys

    sys.path.insert(0, str(ROOT))
    from scripts import export_db_design

    return export_db_design


def test_mysql_ddl_file_matches_orm(exporter):
    """MySQL DDL 导出物与 ORM 元数据一致。"""
    committed = (ROOT / "docs" / "ddl" / "schema.mysql.sql").read_text(encoding="utf-8")
    assert committed == exporter._render_ddl(), (
        "docs/ddl/schema.mysql.sql 已过期，请运行 "
        "python -m scripts.export_db_design 重新导出"
    )


def test_init_mysql_sql_file_matches_orm(exporter):
    """一键建库脚本与 ORM 元数据一致。"""
    committed = (ROOT / "docs" / "ddl" / "init_mysql.sql").read_text(encoding="utf-8")
    assert committed == exporter._render_init_sql(), (
        "docs/ddl/init_mysql.sql 已过期，请运行 "
        "python -m scripts.export_db_design 重新导出"
    )


def test_no_sqlite_artifacts_left(exporter):
    """项目已全量切 MySQL：导出物里不能再有 SQLite 痕迹。"""
    assert not (ROOT / "docs" / "ddl" / "schema.sqlite.sql").exists()
    assert "sqlite" not in exporter._render_ddl().lower()
    assert "sqlite" not in exporter._render_init_sql().lower()


def test_mysql_ddl_declares_engine_and_charset(exporter):
    """每张表都要显式声明 InnoDB + utf8mb4 + utf8mb4_unicode_ci。"""
    ddl = exporter._render_ddl()
    # 一条断言覆盖三项：每张表都带全 ENGINE / CHARSET / COLLATE
    assert ddl.count("ENGINE=InnoDB CHARSET=utf8mb4 COLLATE utf8mb4_unicode_ci") == 20


def test_long_content_columns_use_longtext(exporter):
    """长文本列必须是 LONGTEXT：MySQL 的 TEXT 只有 64KB，整章 Markdown 会超。"""
    ddl = exporter._render_ddl()
    assert ddl.count("LONGTEXT") == 6
    snapshot = exporter._snapshot()
    types = {
        (t["name"], c["name"]): c["type"]
        for t in snapshot["tables"]
        for c in t["columns"]
    }
    assert types[("chapters", "content_md")] == "LONGTEXT"
    assert types[("videos", "course_document")] == "LONGTEXT"
    assert types[("videos", "summary")] == "LONGTEXT"
    assert types[("sales_messages", "message")] == "LONGTEXT"
    assert types[("teaching_messages", "message")] == "LONGTEXT"


def test_design_document_matches_orm(exporter):
    """设计文档与 ORM 元数据一致。"""
    committed = (ROOT / "docs" / "数据库设计.md").read_text(encoding="utf-8")
    assert committed == exporter._render_markdown()


def test_schema_json_snapshot_matches_orm(exporter):
    """结构快照与 ORM 元数据一致。"""
    committed = json.loads((ROOT / "docs" / "ddl" / "schema.json").read_text(encoding="utf-8"))
    assert committed == exporter._snapshot()


def test_snapshot_covers_twenty_tables(exporter):
    """20 张表一张不多一张不少（13 张基础业务表 + 候选题池表 + 6 张后台管理表）。"""
    snapshot = exporter._snapshot()
    assert snapshot["tableCount"] == 20
    names = {t["name"] for t in snapshot["tables"]}
    assert names == {
        "admin_audit_logs",
        "admin_users",
        "chapters",
        "courses",
        "documents",
        "kb_chunks",
        "kb_documents",
        "kb_index_versions",
        "kb_retrieval_settings",
        "leads",
        "practice_answers",
        "practice_questions",
        "practice_sessions",
        "question_pool",
        "sales_messages",
        "student_courses",
        "student_video_progress",
        "students",
        "teaching_messages",
        "videos",
    }


def test_every_table_has_owner_and_purpose(exporter):
    """每张表都要写明归属与用途，不能留空。"""
    for table in exporter._snapshot()["tables"]:
        assert table["owner"] not in ("", "未分配"), table["name"]
        assert table["purpose"], table["name"]


def test_api_field_names_are_camel_case(exporter):
    """API 字段名一律驼峰。

    契约（02 文档 `4）里主键与 name 列用语义化名称（courseId / studentName ...），
    走 API_FIELD_OVERRIDES 覆盖表；其余列按 snake_case -> camelCase。
    具体名字是否与契约逐字一致，由 test_contract_conformance.py 对账契约原文。
    """
    for table in exporter._snapshot()["tables"]:
        for col in table["columns"]:
            # 契约里标 "—" 的列表示"永不出接口"（admin_users.password_hash 只存哈希），不做驼峰校验
            if col["apiName"] == "—":
                continue
            assert "_" not in col["apiName"], f"{table['name']}.{col['name']} 的 API 名未转驼峰"
            assert col["apiName"][0].islower()
            override = exporter.API_FIELD_OVERRIDES.get(table["name"], {}).get(col["name"])
            if override:
                assert col["apiName"] == override
            else:
                assert col["apiName"] == exporter.to_camel(col["name"])


def test_mysql_ddl_contains_charset_import_hint(exporter):
    """DDL 头必须写明导入时要带字符集，否则中文注释会乱码。"""
    ddl = exporter._render_ddl()
    assert "--default-character-set=utf8mb4" in ddl
    assert "utf8mb4_unicode_ci" in ddl


def test_design_document_contains_all_tables(exporter):
    """设计文档正文里每个表都要出现。"""
    doc = exporter._render_markdown()
    for table in exporter._snapshot()["tables"]:
        assert f"### `{table['name']}`" in doc


def test_id_prefix_table_is_complete(exporter):
    """ID 前缀表与 id_util 的常量一致。"""
    from shared.common.util.id_util import ID_PREFIXES

    snapshot = exporter._snapshot()
    assert snapshot["idPrefixes"] == list(ID_PREFIXES)
    # D-14：只有 16 个前缀是本系统自建的，courseId/chapterId/videoId/studentId 是外部透传
    assert len(ID_PREFIXES) == 16


def test_logical_relations_reference_real_tables(exporter):
    """逻辑关联引用的表都必须真实存在（避免文档写飞）。"""
    tables = {t["name"] for t in exporter._snapshot()["tables"]}
    for rel in exporter.LOGICAL_RELS:
        assert rel["from"].split(".")[0] in tables, rel
        assert rel["to"].split(".")[0] in tables, rel
