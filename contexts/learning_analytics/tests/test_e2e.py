"""学情模块完整 HTTP 链路测试。

链路覆盖：

    HTTP 请求
    -> Interface 路由
    -> Application 用例
    -> MySQL 只读 Repository
    -> Domain 统计
    -> LLM Adapter（FakeLLM）
    -> 统一响应

数据库使用本机 mysql_test；模型使用 FakeLLM，不访问网络或真实 DeepSeek。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.dependencies import get_session
from api.handlers import register_exception_handlers
from api.routes.analytics import router
from contexts.learning_analytics.interface.dependencies import get_attribution_llm
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.observability.tracing import TraceIdMiddleware

STUDENT = "stu_e2e"


def seed(engine) -> None:
    """写入一条可通过完整学情链路的独立测试数据。

    使用 e2e_ 前缀避免影响其他测试。数据包含一次已提交练习，其中多选答错、
    主观题得到 0.5 分，因此章节正确率为 0%，可以验证趋势和薄弱点。
    """
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        db.add_all(
            [
                Student(id=STUDENT, name="端到端学生"),
                StudentCourse(id="sc_e2e", student_id=STUDENT, course_id="course-e2e"),
                Chapter(
                    id="chapter-e2e",
                    course_id="course-e2e",
                    document_id="doc-e2e",
                    title="端到端章节",
                ),
                Video(
                    id="video-e2e",
                    course_id="course-e2e",
                    chapter_id="chapter-e2e",
                    title="端到端视频",
                ),
                StudentVideoProgress(
                    id="progress-e2e",
                    student_id=STUDENT,
                    video_id="video-e2e",
                    chapter_id="chapter-e2e",
                    completed_at=datetime(2026, 12, 10, 8, 0),
                ),
                PracticeSession(
                    id="pr_e2e",
                    student_id=STUDENT,
                    course_id="course-e2e",
                    course_title="端到端课程",
                    session_type="practice",
                    status="submitted",
                    started_at=datetime(2026, 12, 10, 9, 0),
                    submitted_at=datetime(2026, 12, 10, 9, 30),
                ),
                PracticeQuestion(
                    id="q_e2e_1",
                    practice_id="pr_e2e",
                    video_id="video-e2e",
                    question_type="multi_choice",
                ),
                PracticeQuestion(
                    id="q_e2e_2",
                    practice_id="pr_e2e",
                    video_id="video-e2e",
                    question_type="short_answer",
                ),
                PracticeAnswer(
                    id="ans_e2e_1",
                    practice_id="pr_e2e",
                    question_id="q_e2e_1",
                    student_id=STUDENT,
                    is_correct=False,
                    score=Decimal("0"),
                    answered_at=datetime(2026, 12, 10, 9, 10),
                ),
                PracticeAnswer(
                    id="ans_e2e_2",
                    practice_id="pr_e2e",
                    question_id="q_e2e_2",
                    student_id=STUDENT,
                    is_correct=False,
                    score=Decimal("0.5"),
                    answered_at=datetime(2026, 12, 10, 9, 20),
                ),
            ]
        )


def make_app(engine) -> tuple[FastAPI, FakeLLMAdapter]:
    """创建实际链路应用，并替换请求级 Session 和 LLM。"""
    app = FastAPI()
    app.add_middleware(TraceIdMiddleware)
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/analytics")
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"video-e2e","reason":"多选题先复习本章核心概念，再完成两道同类题。"}]}']
    )

    def db_dep():
        with factory() as db:
            yield db

    app.dependency_overrides[get_session] = db_dep
    app.dependency_overrides[get_attribution_llm] = lambda: llm
    return app, llm


def test_http_mysql_domain_and_fake_llm(mysql_test_engine) -> None:
    """验证真实 HTTP + MySQL + Domain + FakeLLM 完整链路。"""
    seed(mysql_test_engine)
    app, llm = make_app(mysql_test_engine)
    with TestClient(app) as client:
        first = client.get(f"/api/v1/analytics/student/{STUDENT}")
        second = client.get(f"/api/v1/analytics/student/{STUDENT}")
    assert first.status_code == second.status_code == 200

    data = first.json()["data"]
    assert data["profile"] == {
        "studentId": STUDENT,
        "courseCount": 1,
        "completedVideoCount": 1,
        "totalVideoCount": 1,
        "overallAccuracy": 0.0,
        "subjectiveAvgScore": 0.5,
        "lastActiveAt": "2026-12-10T17:20:00+08:00",
    }
    assert data["trend"] == [
        {
            "chapterId": "video-e2e",
            "chapterTitle": "端到端课程 · 端到端视频",
            "date": "2026-12-10",
            "accuracy": 0.0,
            "courseId": "course-e2e",
            "courseTitle": "端到端课程",
        }
    ]
    assert data["weakPoints"][0]["reason"] == "多选题先复习本章核心概念，再完成两道同类题。"
    assert second.json()["data"] == data
    # 第一次调用 FakeLLM，第二次命中进程级 ReasonCache。
    assert llm.call_count == 1
