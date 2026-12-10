r"""种子数据脚本（组长维护）。

依据 D-13：本地种子数据 + ACL 桩，脚本写入同步缓存表，
让全链路（营销 / 答疑 / 练习 / 考试 / 学情）可离线跑通。

ID 口径（D-14）：
- documents 是自建文档 -> doc_{12 位十六进制}（本脚本用确定性派生值，保证幂等）
- courses / chapters / videos / students 是**既有系统的外部透传 ID**，
  原样保留上游形态（雪花 ID 字符串），不加前缀、不转数字

用法：

    .venvScriptspython.exe -m scripts.seed_data
    .venvScriptspython.exe -m scripts.seed_data --reset
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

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


def _doc_id(seed: str) -> str:
    """自建文档 ID：doc_{12 位十六进制}，由 seed 确定性派生（保证脚本幂等）。"""
    return "doc_" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:12]


#: 外部透传 ID（既有课程系统的真实形态，02 文档 §2.3）
COURSE_ID = "1947866074820304898"
COURSE_ID_2 = "1947866074820304899"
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
        "subject_name": "后端开发",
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

    session.merge(StudentCourse(id="sc_1001_go", student_id="stu_1001", course_id=COURSE_ID))
    session.merge(StudentCourse(id="sc_1002_go", student_id="stu_1002", course_id=COURSE_ID_2))
    session.merge(
        StudentVideoProgress(
            id="svp_1001_01",
            student_id="stu_1001",
            video_id=VIDEO_ID,
            chapter_id=CHAPTER_ID,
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

    # 连接串含口令，打印时必须脱敏（settings.safe_database_url）
    print(f"种子数据写入完成：{counts}；数据库：{settings.safe_database_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
