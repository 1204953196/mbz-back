r"""种子数据脚本（组长维护）。

依据 D-13：本地种子数据 + ACL 桩，脚本写入同步缓存表，
让全链路（营销 / 答疑 / 练习 / 考试 / 学情）可离线跑通。

ID 口径（D-14）：
- documents 是自建文档 -> doc_{12 位十六进制}（本脚本用确定性派生值，保证幂等）
- 官网课程保留上游字符串 ID，本地 Go 示例使用独立课程标识

用法：

    .\.venv\Scripts\python.exe -m scripts.seed_data
    .\.venv\Scripts\python.exe -m scripts.seed_data --reset
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.infrastructure.config import get_settings  # noqa: E402
from shared.infrastructure.db.models import (  # noqa: E402
    Chapter,
    Course,
    Document,
    PracticeSession,
    Student,
    StudentCourse,
    StudentVideoProgress,
    Video,
)
from shared.infrastructure.db.session import get_engine, get_session_factory, init_db  # noqa: E402


def _doc_id(seed: str) -> str:
    """自建文档 ID：doc_{12 位十六进制}，由 seed 确定性派生（保证脚本幂等）。"""
    return "doc_" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:12]


# 旧 Go 示例曾借用官网 Transformer 课程的 ID。演示记录沿用已迁移的独立 ID。
LEGACY_GO_ID = "1947866074820304898"
COURSE_ID = "demo_go_backend"
COURSE_ID_2 = "1947866074820304899"
COURSE_CATALOG = Path(__file__).resolve().parents[1] / "data" / "sales_courses.json"
CHAPTER_ID = "1949536597392482305"
CHAPTER_ID_2 = "1949536597392482306"
VIDEO_ID = "2038618714734256130"
VIDEO_ID_2 = "2038618714734256131"

DOCUMENT_SEED = [
    {
        "id": _doc_id("go-basics"),
        "title": "Go 后端开发实战",
        "source_path": "data/docs/go-basics.md",
    },
]

CHAPTER_SEED = [
    {
        "id": CHAPTER_ID,
        "course_id": COURSE_ID,
        "document_id": _doc_id("go-basics"),
        "title": "Go 语言基础",
        "sort_order": 1,
        "content_md": "# Go 语言基础\n\nGo 是静态编译型语言，天生支持并发。\n",
    },
    {
        "id": CHAPTER_ID_2,
        "course_id": COURSE_ID,
        "document_id": _doc_id("go-basics"),
        "title": "并发编程",
        "sort_order": 2,
        "content_md": "# 并发编程\n\n## goroutine\n\n## channel\n",
    },
]

VIDEO_SEED = [
    {
        "id": VIDEO_ID,
        "course_id": COURSE_ID,
        "chapter_id": CHAPTER_ID,
        "title": "Go 变量与函数",
        "video_source_id": "e0a82f872c4171f180a46733a68f0102",
        "video_original_name": "Go 变量与函数.mp4",
        "sort_order": 1,
        "duration_seconds": 624.811,
        "course_document": (
            "变量声明使用 :=，函数支持多返回值与命名返回值。"
            "本节讲解 := 与 var 的区别、短变量声明的适用场景，以及函数多返回值的常见用法。"
        ),
        "summary": "变量声明、:= 与 var、函数多返回值",
        "status": "Empty",
        "progress": 0.0,
        "is_free": False,
        "play_count": 0,
        "size": 100,
        "version": 1,
        "doc_title": "Go 后端开发实战",
        "doc_url": None,
    },
    {
        "id": VIDEO_ID_2,
        "course_id": COURSE_ID,
        "chapter_id": CHAPTER_ID_2,
        "title": "goroutine 与 channel",
        "video_source_id": "f19b93f9835d28f2915b578d79f1213a",
        "video_original_name": "goroutine 与 channel.mp4",
        "sort_order": 2,
        "duration_seconds": 980.4,
        "course_document": (
            "goroutine 是 Go 的轻量级并发单元，channel 用于 goroutine 间通信。"
            "本节讲解 goroutine 的调度模型、channel 的阻塞语义与 select 用法，以及常见的死锁排查思路。"
        ),
        "summary": "goroutine 调度模型、channel 阻塞与 select、常见死锁排查",
        "status": "Empty",
        "progress": 0.0,
        "is_free": False,
        "play_count": 0,
        "size": 100,
        "version": 1,
        "doc_title": "Go 后端开发实战",
        "doc_url": None,
    },
]

COURSE_SEED = [
    {
        "id": COURSE_ID,
        "name": "Go 后端开发实战",
        "subject_id": "sub_backend",
        "subject_name": "本地演示课程",
        "sub_subject_id": "sub_go",
        "sub_subject_name": "Go 后端",
        "duration_minutes": 96,
        "cover_url": "https://example.com/cover/go.jpg",
        "intro": "从零到独立部署的 Go 后端课程，覆盖并发、数据库与工程化。",
    },
    {
        "id": COURSE_ID_2,
        "name": "Go 高并发进阶",
        "subject_id": "sub_backend",
        "subject_name": "本地演示课程",
        "sub_subject_id": "sub_go",
        "sub_subject_name": "Go 后端",
        "duration_minutes": 72,
        "cover_url": "https://example.com/cover/go-advanced.jpg",
        "intro": "goroutine 调优、内存模型与性能剖析实战。",
    },
]

STUDENT_SEED = [
    {"id": "stu_1001", "name": "张三", "phone": "13812345678"},
    {"id": "stu_1002", "name": "李四", "phone": "13987654321"},
]


def _write_rows(session: Session, model, rows: list[dict], *, fill_missing: bool = False) -> None:
    table = model.__table__
    statement = insert(table).values(sorted(rows, key=lambda row: row["id"]))
    updates = {"id": table.c.id} if fill_missing else {
        key: statement.inserted[key] for key in rows[0] if key != "id"
    }
    session.execute(statement.on_duplicate_key_update(updates))


def seed_courses(session: Session) -> int:
    """补齐官网快照和两门演示课。事务由调用方提交。"""
    rows = json.loads(COURSE_CATALOG.read_text(encoding="utf-8"))
    catalog = {r["id"]: {**r, "duration_minutes": r["duration_minutes"] or 0} for r in rows}
    if len(catalog) != len(rows) or any(r["id"] in catalog for r in COURSE_SEED):
        raise ValueError("官网快照含有重复课程 ID 或占用了本地演示 ID")
    _write_rows(session, Course, list(catalog.values()), fill_missing=True)

    # 插入已锁住同 ID 的现有行。只有确认是旧演示记录才迁移它的关联。
    old = session.get(Course, LEGACY_GO_ID, populate_existing=True, with_for_update=True)
    demo = COURSE_SEED[0]
    if old and old.subject_id == demo["subject_id"] and old.sub_subject_id == demo["sub_subject_id"]:
        if old.name != demo["name"] or old.cover_url != demo["cover_url"]:
            raise ValueError("Transformer 的课程 ID 对应到无法确认的旧课程，请核对后再初始化")
        dest = session.get(Course, COURSE_ID, with_for_update=True)
        if dest is not None and (dest.name, dest.sub_subject_id) != (old.name, old.sub_subject_id):
            raise ValueError("旧 Go 演示课程的迁移目标 ID 已被占用")
        if dest is None:
            saved = {k: getattr(old, k) for k in demo}
            saved.update(id=COURSE_ID, subject_name=demo["subject_name"])
            session.add(Course(**saved, created_at=old.created_at))
            session.flush()
        for model in (Chapter, Video, StudentCourse, PracticeSession):
            session.execute(update(model).where(model.course_id == LEGACY_GO_ID).values(course_id=COURSE_ID))
        for field, value in catalog[LEGACY_GO_ID].items():
            setattr(old, field, value)
        session.flush()

    _write_rows(session, Course, COURSE_SEED, fill_missing=True)
    second = COURSE_SEED[1]
    session.execute(update(Course).where(
        Course.id == second["id"], Course.name == second["name"], Course.cover_url == second["cover_url"],
        Course.subject_id == second["subject_id"], Course.subject_name == "后端开发",
    ).values(subject_name=second["subject_name"]))
    return len(catalog) + len(COURSE_SEED)


def prepare_sales_catalog(session: Session) -> int:
    """新演示库同时准备演练资料，已有库只补齐课程。"""
    if session.scalar(select(Course.id).limit(1)) is None:
        return seed(session)["courses"]
    count = seed_courses(session)
    session.commit()
    return count


def seed(session: Session) -> dict[str, int]:
    """补齐课程并初始化离线全链路演练资料。"""
    counts = {"courses": seed_courses(session)}
    for model, rows in ((Document, DOCUMENT_SEED), (Chapter, CHAPTER_SEED),
                        (Video, VIDEO_SEED), (Student, STUDENT_SEED)):
        _write_rows(session, model, rows)
        counts[model.__tablename__] = len(rows)
    _write_rows(session, StudentCourse, [
        {"id": "sc_1001_go", "student_id": "stu_1001", "course_id": COURSE_ID},
        {"id": "sc_1002_go", "student_id": "stu_1002", "course_id": COURSE_ID_2},
    ])
    _write_rows(session, StudentVideoProgress, [{
        "id": "svp_1001_01", "student_id": "stu_1001", "video_id": VIDEO_ID, "chapter_id": CHAPTER_ID,
    }])
    session.commit()
    return counts


def main(argv: list[str] | None = None) -> int:
    """脚本入口。"""
    parser = argparse.ArgumentParser(description="写入本地种子数据")
    parser.add_argument("--reset", action="store_true", help="先删表再建表（清空数据库）")
    args = parser.parse_args(argv)

    settings = get_settings()
    engine = get_engine(settings.database_url)
    if args.reset:
        from shared.infrastructure.db.base import Base

        Base.metadata.drop_all(bind=engine)
    init_db(settings.database_url)

    factory = get_session_factory(settings.database_url)
    with factory() as session:
        counts = seed(session)

    # 连接串含口令，打印时必须脱敏（settings.safe_database_url）
    print(f"种子数据写入完成：{counts}；数据库：{settings.safe_database_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
