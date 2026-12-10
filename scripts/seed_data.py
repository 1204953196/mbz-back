r"""种子数据脚本（组长维护）。

依据 D-13：本地种子数据 + ACL 桩，脚本写入同步缓存表，
让全链路（营销 / 答疑 / 练习 / 考试 / 学情）可离线跑通。

用法：

    .venv\Scripts\python.exe -m scripts.seed_data
    .venv\Scripts\python.exe -m scripts.seed_data --reset
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.infrastructure.config import get_settings  # noqa: E402
from shared.infrastructure.db.models import (  # noqa: E402
    Chapter,
    Course,
    Document,
    Student,
    StudentCourse,
    StudentVideoProgress,
    Video,
)
from shared.infrastructure.db.session import get_engine, get_session_factory, init_db  # noqa: E402

DOCUMENT_SEED = [
    {
        "id": "doc_go_basics",
        "title": "Go 后端开发实战",
        "source_path": "data/docs/go-basics.md",
    },
]

CHAPTER_SEED = [
    {
        "id": "cha_go_basics",
        "document_id": "doc_go_basics",
        "title": "Go 语言基础",
        "sort_order": 1,
        "content_md": "# Go 语言基础\n\nGo 是静态编译型语言，天生支持并发。\n",
    },
    {
        "id": "cha_go_concurrency",
        "document_id": "doc_go_basics",
        "title": "并发编程",
        "sort_order": 2,
        "content_md": "# 并发编程\n\n## goroutine\n\n## channel\n",
    },
]

VIDEO_SEED = [
    {
        "id": "vid_go_01",
        "chapter_id": "cha_go_basics",
        "title": "Go 变量与函数",
        "duration_seconds": 1800,
        "sort_order": 1,
        "content_md": (
            "变量声明使用 :=，函数支持多返回值与命名返回值。"
            "本节讲解 := 与 var 的区别、短变量声明的适用场景，以及函数多返回值的常见用法。"
        ),
        "summary": "变量声明、:= 与 var、函数多返回值",
    },
    {
        "id": "vid_go_02",
        "chapter_id": "cha_go_concurrency",
        "title": "goroutine 与 channel",
        "duration_seconds": 2400,
        "sort_order": 2,
        "content_md": (
            "goroutine 是 Go 的轻量级并发单元，channel 用于 goroutine 间通信。"
            "本节讲解 goroutine 的调度模型、channel 的阻塞语义与 select 用法，以及常见的死锁排查思路。"
        ),
        "summary": "goroutine 调度模型、channel 阻塞与 select、常见死锁排查",
    },
]

COURSE_SEED = [
    {
        "id": "cou_go_01",
        "name": "Go 后端开发实战",
        "subject_id": "sub_backend",
        "subject_name": "后端开发",
        "sub_subject_id": "sub_go",
        "sub_subject_name": "Go 后端",
        "duration_minutes": 96,
        "cover_url": "https://example.com/cover/go.jpg",
        "intro": "从零到独立部署的 Go 后端课程，覆盖并发、数据库与工程化。",
    },
    {
        "id": "cou_go_02",
        "name": "Go 高并发进阶",
        "subject_id": "sub_backend",
        "subject_name": "后端开发",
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


def seed(session: Session) -> dict[str, int]:
    """写入种子数据（幂等：按主键覆盖）。"""
    counts = {"documents": 0, "chapters": 0, "videos": 0, "courses": 0, "students": 0}

    for item in DOCUMENT_SEED:
        session.merge(Document(**item))
        counts["documents"] += 1
    for item in CHAPTER_SEED:
        session.merge(Chapter(**item))
        counts["chapters"] += 1
    for item in VIDEO_SEED:
        session.merge(Video(**item))
        counts["videos"] += 1
    for item in COURSE_SEED:
        session.merge(Course(**item))
        counts["courses"] += 1
    for item in STUDENT_SEED:
        session.merge(Student(**item))
        counts["students"] += 1

    session.merge(StudentCourse(id="sc_1001_go", student_id="stu_1001", course_id="cou_go_01"))
    session.merge(StudentCourse(id="sc_1002_go", student_id="stu_1002", course_id="cou_go_02"))
    session.merge(
        StudentVideoProgress(
            id="svp_1001_01",
            student_id="stu_1001",
            video_id="vid_go_01",
            chapter_id="cha_go_basics",
        )
    )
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

    print(f"种子数据写入完成：{counts}；数据库：{settings.database_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
