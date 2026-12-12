"""启动本模块的本机端到端验收环境。"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from dotenv import load_dotenv
from sqlalchemy import inspect
from sqlalchemy.engine import make_url

from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video
from shared.infrastructure.db.session import get_engine, get_session_factory

CONTEXTS = Path(__file__).resolve().parents[1]
FIXTURE = CONTEXTS.parents[1] / "mbz-front" / "src" / "views" / "practice" / "demoCatalog.json"
LOCAL_LLM = CONTEXTS / "exam_paper_generation" / ".env"
LOCAL_DB = LOCAL_LLM.parent / ".venv" / "mysql" / ".env"


def prepare() -> None:
    """只在本模块 3307 的隔离库同步演示数据，保留已作答历史。"""
    load_dotenv(LOCAL_DB, override=True)
    load_dotenv(LOCAL_LLM, override=True)
    settings = get_settings()
    url = make_url(settings.database_url)
    if (url.host, url.port, url.database) != ("127.0.0.1", 3307, "mbz_practice_test"):
        raise SystemExit("请先配置本机 3307 的 mbz_practice_test 隔离库")
    if settings.llm_provider != "deepseek" or not settings.deepseek_api_key:
        raise SystemExit("本地验收需要出题模块 .env 中的 DeepSeek 配置")

    # 本机系统代理曾使 DeepSeek 的 TLS 连接失败。只为配置的模型主机设置直连，
    # 避免改动其他域名或部署环境的代理策略。
    llm_host = urlsplit(settings.deepseek_base_url).hostname
    if llm_host:
        no_proxy = os.environ.get("NO_PROXY", "")
        os.environ["NO_PROXY"] = ",".join(filter(None, (no_proxy, llm_host)))

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    student_id = fixture["studentId"]
    course = fixture["course"]
    with get_session_factory().begin() as session:
        session.merge(Student(id=student_id, name="练习验收学生"))
        session.merge(Course(id=course["id"], name=course["title"]))
        session.merge(
            StudentCourse(id="practice_demo_enrollment", student_id=student_id, course_id=course["id"])
        )
        for material in fixture["materials"]:
            video_id = material["videoId"]
            session.merge(
                Video(
                    id=video_id,
                    course_id=course["id"],
                    chapter_id=material["chapterId"],
                    title=material["title"],
                    sort_order=material["sortOrder"],
                    duration_seconds=material["durationSeconds"],
                    course_document=material["courseDocument"],
                    summary=material["summary"],
                )
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-only", action="store_true", help="仅同步演示课程与课件")
    parser.add_argument("--practice-daily-limit", type=int, default=5, help="本地自主练习每日出题次数")
    args = parser.parse_args()
    if args.practice_daily_limit < 1:
        parser.error("--practice-daily-limit 必须大于 0")
    prepare()
    if not args.seed_only:
        os.environ["MBZ_LOCAL_PRACTICE_DAILY_LIMIT"] = str(args.practice_daily_limit)
        # 仅本机隔离库启动器启用固定演示账号，客户端不能选择其他学生。
        os.environ["MBZ_LOCAL_PRACTICE_STUDENT"] = json.loads(FIXTURE.read_text(encoding="utf-8"))[
            "studentId"
        ]
        inspector = inspect(get_engine())
        if not all(inspector.has_table(name) for name in ("practice_tasks", "practice_task_checkpoints")):
            raise SystemExit("缺少练习任务表，请先在隔离库应用练习任务迁移")
        # 测试端和工作进程共用当前隔离库、模型及额度配置，退出时关闭子进程。
        worker = subprocess.Popen([sys.executable, "-B", "-m", "api.practice_worker"])
        try:
            uvicorn.run("api.main:app", host="127.0.0.1", port=8000)
        finally:
            worker.terminate()
            worker.wait(timeout=10)


if __name__ == "__main__":
    main()
