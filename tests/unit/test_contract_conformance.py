"""契约一致性单测：02 文档（唯一字段来源）与代码 / 导出物的逐字段对账。

02 文档 §4 用 markdown 表冻结了 13 张表的 DB 列 / API 字段 / 类型。本测试**直接解析该文档**，
把它与 ORM 模型、导出器的 API 字段映射逐项比对：

- 契约里有的列，ORM 必须有且类型一致；
- ORM 里有的列，契约里必须列出（created_at 由 `4 前言"所有表 created_at 非空"兜底）；
- **API 字段名必须与契约逐字一致**——契约里主键是语义化名称
  （courses.id -> courseId、practice_sessions.id -> practiceId、
  courses.name -> courseName），不是朴素 to_camel 的结果。

契约一旦改动而代码没跟上，本测试立即失败。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs" / "02-统一字段与数据契约.md"

TABLE_HEADER_RE = re.compile(r"^####\s+" + chr(96) + r"([a-z_]+)" + chr(96))
BACKTICK_RE = re.compile(chr(96) + r"([^" + chr(96) + r"]+)" + chr(96))


# --------------------------------------------------------------------------
# 契约解析
# --------------------------------------------------------------------------
def _read_contract() -> str:
    assert CONTRACT.exists(), f"缺少契约文档：{CONTRACT}"
    return CONTRACT.read_text(encoding="utf-8")


def _split_multi(value: str) -> list[str]:
    """拆分并列写法："created_at / updated_at" -> ["created_at", "updated_at"]。"""
    return [part.strip() for part in value.split("/") if part.strip()]


def _clean(cell: str) -> str:
    s = cell.strip().replace("**", "").replace("`", "").replace(chr(96), "")
    return s.strip()


def _section(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    finish = text.index(end, begin)
    return text[begin:finish]


def _rows(section: str) -> list[list[str]]:
    """取 markdown 表格的数据行（跳过表头与分隔行）。

    返回**原始**单元格：反引号必须保留，枚举取值要从反引号里提取；
    需要纯文本时由调用方再过一遍 _clean。
    """
    out = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = line.strip("|").split("|")
        if len(cells) < 2:
            continue
        first = _clean(cells[0])
        if not first or first == "DB 列" or set(first) <= {"-", ":"}:
            continue
        out.append(cells)
    return out


def _parse_tables(text: str) -> dict[str, dict[str, tuple[str, str]]]:
    """解析 `4：{表名: {DB 列: (API 字段, 类型)}}"""
    section = _section(text, "## 4. 数据表字段", "## 5.")
    tables: dict[str, dict[str, tuple[str, str]]] = {}
    current: str | None = None
    #: (DB 列, API 字段, 类型) 在表格行里的列偏移。
    #: videos 表多一列"上游字段"，故偏移为 (1, 2, 3)。
    offsets = (0, 1, 2)
    for raw in section.splitlines():
        line = raw.strip()
        matched = TABLE_HEADER_RE.match(line)
        if matched:
            current = matched.group(1)
            tables[current] = {}
            offsets = (0, 1, 2)
            continue
        if line.startswith("### "):
            current = None
            continue
        if current and line.startswith("|"):
            cells = line.strip("|").split("|")
            if len(cells) < 3:
                continue
            head = _clean(cells[0])
            if head == "上游字段":
                # videos 表：上游字段 | DB 列 | API 字段 | 类型 | 说明
                offsets = (1, 2, 3)
                continue
            if head == "DB 列" or set(head) <= {"-", ":"}:
                continue
            db_col = _clean(cells[offsets[0]])
            api_field = _clean(cells[offsets[1]])
            col_type = _clean(cells[offsets[2]])
            # D-07：create_time -> created_at，取改名后的列名
            if "→" in db_col:
                db_col = _clean(db_col.split("→")[-1])
            # 一行可能并列多列（如 "created_at / updated_at"、"model_name / dim"），逐列登记
            cols = _split_multi(db_col)
            apis = _split_multi(api_field)
            types = _split_multi(col_type)
            if len(types) != len(cols):
                types = [types[0] if types else ""] * len(cols)
            for col, api, column_type in zip(cols, apis, types, strict=False):
                tables[current][col] = (api, column_type)
    return tables


def _parse_enum_rows(text: str, start: str, end: str) -> list[tuple[str, list[str]]]:
    """解析枚举小节：[(枚举名, [取值...])]"""
    section = _section(text, start, end)
    out = []
    for cells in _rows(section):
        name = _clean(cells[0])
        values = BACKTICK_RE.findall(cells[1])
        if name and values:
            out.append((name, values))
    return out


def _normalize_type(raw: str) -> str:
    s = raw.strip()
    if s.startswith("String("):
        return "VARCHAR(" + s[len("String(") : -1] + ")"
    if s.startswith("Numeric("):
        return "NUMERIC(" + s[len("Numeric(") : -1].replace(",", ", ") + ")"
    return {
        "Text": "TEXT",
        "LongText": "LONGTEXT",
        "BigInt": "BIGINT",
        "Int": "INTEGER",
        "Boolean": "BOOLEAN",
        "JSON": "JSON",
        "DateTime": "DATETIME",
    }.get(s, s)


# --------------------------------------------------------------------------
# 夹具
# --------------------------------------------------------------------------
@pytest.fixture(scope="module")
def contract_text() -> str:
    return _read_contract()


@pytest.fixture(scope="module")
def contract_tables(contract_text: str) -> dict[str, dict[str, tuple[str, str]]]:
    return _parse_tables(contract_text)


@pytest.fixture(scope="module")
def orm_tables():
    import shared.infrastructure.db.models  # noqa: F401
    from shared.infrastructure.db.base import Base

    return {t.name: t for t in Base.metadata.sorted_tables}


@pytest.fixture(scope="module")
def exporter():
    import sys

    sys.path.insert(0, str(ROOT))
    from scripts import export_db_design

    return export_db_design


# --------------------------------------------------------------------------
# 表级
# --------------------------------------------------------------------------
def test_contract_tables_match_orm_tables(contract_tables, orm_tables):
    """契约的 20 张表与 ORM 一一对应，不多不少。"""
    assert set(contract_tables) == set(orm_tables)
    assert len(contract_tables) == 20


# --------------------------------------------------------------------------
# 字段级
# --------------------------------------------------------------------------
def test_contract_columns_exist_in_orm_with_same_type(contract_tables, orm_tables):
    """契约里每一列，ORM 都必须有且类型一致。"""
    problems = []
    for table_name, columns in contract_tables.items():
        orm_table = orm_tables[table_name]
        orm_columns = {c.name: c for c in orm_table.columns}
        for db_col, (_api_field, col_type) in columns.items():
            if db_col not in orm_columns:
                problems.append(f"{table_name}.{db_col} 契约有、ORM 缺")
                continue
            actual = _normalize_type(str(orm_columns[db_col].type))
            if actual != _normalize_type(col_type):
                problems.append(
                    f"{table_name}.{db_col} 类型不一致：契约 {col_type} vs ORM {actual}"
                )
    assert not problems, "\n".join(problems)


def test_orm_has_no_column_outside_contract(contract_tables, orm_tables):
    """ORM 不得有契约未列出的列（created_at 由 `4 前言兜底）。"""
    problems = []
    for table_name, orm_table in orm_tables.items():
        listed = set(contract_tables[table_name])
        for orm_column in orm_table.columns:
            if orm_column.name in listed:
                continue
            # `4 前言：所有表 created_at 非空
            if orm_column.name == "created_at":
                continue
            problems.append(f"{table_name}.{orm_column.name} ORM 有、契约未列")
    assert not problems, "\n".join(problems)


def test_created_at_exists_and_is_not_null(orm_tables):
    """`4 前言：所有表都有非空 created_at。"""
    for table_name, orm_table in orm_tables.items():
        column = orm_table.columns["created_at"]
        assert not column.nullable, f"{table_name}.created_at 应为非空"


def test_api_field_names_match_contract(contract_tables, exporter):
    """导出器的 API 字段名必须与契约逐字一致（主键是语义化名称）。"""
    problems = []
    for table in exporter._snapshot()["tables"]:
        exported = {c["name"]: c["apiName"] for c in table["columns"]}
        for db_col, (api_field, _type) in contract_tables[table["name"]].items():
            actual = exported.get(db_col)
            if actual is None:
                problems.append(f"{table['name']}.{db_col} 导出物缺该列")
            elif actual != api_field:
                problems.append(
                    f"{table['name']}.{db_col} API 字段名不一致："
                    f"契约 {api_field} vs 导出物 {actual}"
                )
    assert not problems, "\n".join(problems)


def test_contract_uses_semantic_primary_key_names(contract_tables):
    """契约把主键映射成语义化 API 名，朴素驼峰会出错——这里钉住关键几项。"""
    expected = {
        "documents": "documentId",
        "chapters": "chapterId",
        "videos": "videoId",
        "courses": "courseId",
        "students": "studentId",
        "leads": "leadId",
        "sales_messages": "messageId",
        "teaching_messages": "messageId",
        "practice_sessions": "practiceId",
        "practice_questions": "questionId",
        "practice_answers": "answerId",
    }
    problems = [
        f"{table}.id 契约 API 名为 {contract_tables[table]['id'][0]}，期望 {want}"
        for table, want in expected.items()
        if contract_tables[table]["id"][0] != want
    ]
    assert not problems, "\n".join(problems)
    # name 列同样是语义化命名
    assert contract_tables["courses"]["name"][0] == "courseName"
    assert contract_tables["students"]["name"][0] == "studentName"


# --------------------------------------------------------------------------
# 枚举与 ID
# --------------------------------------------------------------------------
def test_enum_dictionary_matches_contract(contract_text, exporter):
    """导出器的枚举字典必须与契约 `3.2 完全一致。"""
    contract_enums = dict(_parse_enum_rows(contract_text, "### 3.2 其他枚举", "## 4."))
    exported = {
        name: {v.strip() for v in values.split("/")} for name, values, _ in exporter.ENUMS
    }
    for name, values in contract_enums.items():
        if name == "codeBlockMinLines":
            continue
        assert name in exported, f"导出物缺少枚举 {name}"
        assert exported[name] == set(values), (
            f"{name} 取值不一致：契约 {sorted(values)} vs 导出物 {sorted(exported[name])}"
        )


def test_constants_match_contract(contract_text, exporter):
    """契约里的常量必须出现在导出物中。"""
    contract_constants = dict(_parse_enum_rows(contract_text, "### 3.2 其他枚举", "## 4."))
    exported = {name: value for name, value, _ in exporter.CONSTANTS}
    assert "codeBlockMinLines" in contract_constants
    assert exported.get("codeBlockMinLines") == "15"


def test_question_types_match_contract_and_ports(contract_text):
    """`3.1 题型四值必须与出题端口常量一致（D-04）。"""
    rows = _rows(_section(contract_text, "### 3.1 题型", "### 3.2"))
    question_types = set()
    for cells in rows:
        candidate = _clean(cells[0])
        if candidate and candidate != "领域枚举（DB + API，权威）":
            question_types.add(candidate)
    assert question_types == {"multi_choice", "short_answer", "code_fill", "scenario"}

    from contexts.self_practice.domain.ports import (
        QUESTION_TYPE_CODE_FILL,
        QUESTION_TYPE_MULTI_CHOICE,
        QUESTION_TYPE_SCENARIO,
        QUESTION_TYPE_SHORT_ANSWER,
    )

    assert {
        QUESTION_TYPE_MULTI_CHOICE,
        QUESTION_TYPE_SHORT_ANSWER,
        QUESTION_TYPE_CODE_FILL,
        QUESTION_TYPE_SCENARIO,
    } == question_types


def test_id_prefixes_match_contract(contract_text):
    """`2 的 ID 前缀表必须与 id_util 的常量一致。"""
    rows = _rows(_section(contract_text, "## 2. ID 规则与前缀表", "## 3."))
    contract_prefixes = {
        _clean(r[0]).rstrip("_") for r in rows if _clean(r[0]).endswith("_")
    }

    from shared.common.util.id_util import ID_PREFIXES

    assert contract_prefixes == set(ID_PREFIXES)


# --------------------------------------------------------------------------
# 开发包副本一致性
# --------------------------------------------------------------------------
#: 小组开发包清单：(仓库正本相对 docs/ 的路径, 工作区分发副本相对工作区根的路径)
GROUP_PACKAGE_FILES = (
    ("AGENTS.md", "AGENTS.md"),
    ("00-总览-范围分组与里程碑.md", "docs/00-总览-范围分组与里程碑.md"),
    ("01-统一约束规范.md", "docs/01-统一约束规范.md"),
    ("02-统一字段与数据契约.md", "docs/02-统一字段与数据契约.md"),
    ("03-任务卡-组长.md", "docs/03-任务卡-组长.md"),
    ("04-任务卡-组员1-练习闭环.md", "docs/04-任务卡-组员1-练习闭环.md"),
    ("05-任务卡-组员2-营销客服.md", "docs/05-任务卡-组员2-营销客服.md"),
    ("06-任务卡-组员3-答疑助教.md", "docs/06-任务卡-组员3-答疑助教.md"),
    ("07-任务卡-组员4-学情分析.md", "docs/07-任务卡-组员4-学情分析.md"),
    ("08-组长模块完成情况清单.md", "docs/08-组长模块完成情况清单.md"),
)


@pytest.mark.parametrize(
    ("repo_rel", "mirror_rel"),
    GROUP_PACKAGE_FILES,
    ids=[repo_rel for repo_rel, _ in GROUP_PACKAGE_FILES],
)
def test_group_package_matches_distributed_copy(repo_rel: str, mirror_rel: str):
    """仓库内的开发包正本必须与工作区分发副本逐字节一致，防止分发时漂移。

    开发包正本随本仓库版本化（`docs/AGENTS.md` + `docs/00~08`），
    工作区根目录保留同名分发副本供成员与 AI 代理阅读；两边任一文件
    单独改动都会造成"代理按旧规范写代码、正本却显示已同步"的静默漂移，
    所以逐文件比对字节内容，不一致时点名是哪一个文件。
    """
    repo_file = ROOT / "docs" / repo_rel
    mirror = ROOT.parent.parent / mirror_rel
    assert repo_file.exists(), f"仓库内缺少开发包正本：docs/{repo_rel}"
    if not mirror.exists():
        pytest.skip(f"工作区分发副本不存在（单机仓库场景）：{mirror_rel}")
    assert repo_file.read_bytes() == mirror.read_bytes(), (
        f"开发包正本 docs/{repo_rel} 与工作区分发副本 {mirror_rel} 不一致，"
        "请以仓库为准重新拷贝"
    )
