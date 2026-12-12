"""在隔离 MySQL 库验证练习事务、配额与任务租约。

可用 ``mbz_test``（标准 pytest 夹具）或 ``mbz_practice_test``（独立隔离库）。
每个用例开始前会清空任务表，避免共享库里的历史任务被 ``claim`` 误取。

在仓库根目录运行（独立隔离库，关闭根 conftest）：

    python -m pytest --noconftest -q contexts/self_practice/tests/test_mysql_workflow.py
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, func, inspect, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from api.dependencies import get_llm, get_session
from api.handlers import register_exception_handlers
from api.practice_worker import execute
from api.routes import practice as practice_routes
from contexts.exam_paper_generation.sample_model import SampleBatchModel
from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.domain.ports import GradeResult, Question, QuestionPlan
from contexts.self_practice.infrastructure.checkpoint_model import CheckpointModel
from contexts.self_practice.infrastructure.course_source import CourseSource
from contexts.self_practice.infrastructure.repository import PracticeRepository
from contexts.self_practice.infrastructure.task_schema import checkpoints as checkpoint_table
from contexts.self_practice.infrastructure.task_schema import metadata as task_metadata
from contexts.self_practice.infrastructure.task_schema import tasks as task_table
from contexts.self_practice.infrastructure.task_store import PracticeTasks, TaskLeaseLost
from shared.common.exception.base import ConflictException, DailyQuotaExceededException
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video
from shared.infrastructure.llm.fake import FakeLLMAdapter


class StubGeneration:
    """提供一题合法的生成结果，把测试重点放在真实事务。"""

    @staticmethod
    def plan_counts(content_length):
        return QuestionPlan(multi_choice=1)

    @staticmethod
    def generate(content, plan, videos):
        return [
            Question(
                question_type="multi_choice",
                video_id=videos[0]["videoId"],
                stem="哪项正确？",
                options=[],
                blanks=[],
                reference_answer={"indexes": [0]},
            )
        ]

    def generate_chapter_exam(self, videos):
        return self.generate("", QuestionPlan(multi_choice=1), videos)


class StubGrading:
    @staticmethod
    def grade(questions, answers):
        return [GradeResult(question_id=item["question_id"], is_correct=True, score=1) for item in questions]


@pytest.fixture
def mysql_case():
    url = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not url:
        pytest.skip("请设置独立的 TEST_DATABASE_URL")
    parsed = make_url(url)
    if parsed.get_backend_name() != "mysql" or parsed.database not in {"mbz_test", "mbz_practice_test"}:
        pytest.skip("仅在 mbz_test / mbz_practice_test 隔离库运行")
    engine = create_engine(parsed, pool_pre_ping=True)
    if not inspect(engine).has_table("practice_sessions"):
        engine.dispose()
        pytest.skip("测试库尚未应用业务表迁移")
    task_metadata.create_all(engine)
    session_factory = sessionmaker(engine, expire_on_commit=False)
    with session_factory.begin() as session:
        session.execute(delete(checkpoint_table))
        session.execute(delete(task_table))
    prefix = uuid4().hex[:12]
    # 使用整数范围外的十进制标识，覆盖真实课程接口的路径和 ID 精度约束。
    suffix = str(int(prefix, 16)).zfill(15)
    student, course, video, chapter = (f"203{suffix}{index}" for index in range(4))
    with session_factory.begin() as session:
        session.add_all(
            [
                Student(id=student, name="事务测试"),
                Course(id=course, name="事务测试课程"),
                StudentCourse(id=prefix, student_id=student, course_id=course),
                Video(
                    id=video,
                    course_id=course,
                    chapter_id=chapter,
                    title="教材",
                    course_document="练习教材",
                    summary="考试摘要",
                    duration_seconds=18.25,
                ),
                StudentVideoProgress(
                    id=prefix,
                    student_id=student,
                    video_id=video,
                    chapter_id=chapter,
                    completed_at=datetime(2026, 12, 10, 16),
                ),
            ]
        )
    try:
        yield session_factory, student, course, video, chapter
    finally:
        # 只清理本次运行生成的唯一 ID，保留测试库里的其他数据。
        with session_factory.begin() as session:
            own_practices = select(PracticeSession.id).where(PracticeSession.student_id == student)
            session.execute(delete(PracticeAnswer).where(PracticeAnswer.student_id == student))
            session.execute(delete(PracticeQuestion).where(PracticeQuestion.practice_id.in_(own_practices)))
            session.execute(delete(PracticeSession).where(PracticeSession.student_id == student))
            session.execute(delete(StudentVideoProgress).where(StudentVideoProgress.id == prefix))
            session.execute(delete(StudentCourse).where(StudentCourse.id == prefix))
            session.execute(delete(Video).where(Video.id == video))
            session.execute(delete(Course).where(Course.id == course))
            session.execute(delete(Student).where(Student.id == student))
        engine.dispose()


def test_real_mysql_quota_submit_and_review(mysql_case):
    factory, student, course, video, chapter = mysql_case
    start_together = Barrier(3, timeout=5)
    abandoned_id = "pr_" + uuid4().hex
    with factory.begin() as db:
        db.add(
            PracticeSession(
                id=abandoned_id,
                student_id=student,
                course_id=course,
                chapter_id=chapter,
                session_type="practice",
                status="in_progress",
                question_count=0,
                video_ids=[video],
                started_at=datetime(2000, 1, 1),
            )
        )

    def start_practice():
        with factory() as db:
            service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
            start_together.wait()
            try:
                return service.start(student, course, [video], "练习教材")
            except DailyQuotaExceededException:
                return None

    with ThreadPoolExecutor(max_workers=3) as executor:
        started = [item for item in executor.map(lambda _: start_practice(), range(3)) if item]
    assert len(started) == 2

    practice_id = started[0]["practice_id"]
    question_id = started[0]["questions"][0]["question_id"]
    with factory() as db:
        assert db.get(PracticeSession, abandoned_id) is None
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
        exam = service.exam(student, course, chapter, [])
        assert exam["session_type"] == "chapter_exam"
        with pytest.raises(DailyQuotaExceededException):
            service.exam(student, course, chapter, [])
        result = service.submit(student, practice_id, [{"question_id": question_id, "answer": [0]}])
        assert result["total_score"] == 100
        with pytest.raises(ConflictException):
            service.submit(student, practice_id, [])
        assert service.history(student, "practice", 1, 20)["total"] == 1
        assert service.detail(student, practice_id)["answers"][0]["answer"] == [0]
        assert db.scalar(select(func.count()).select_from(PracticeAnswer)) >= 1


def test_http_course_to_practice_and_exam_with_real_mysql(mysql_case, monkeypatch):
    """以真实路由和数据库验收课程素材、两类试卷、成绩与回顾。"""
    factory, student, course, video, chapter = mysql_case
    upstream_paths = []

    def upstream(request):
        upstream_paths.append(request.url.path)
        if request.url.path == "/educenter/member/getMemberInfo":
            identity = student if request.headers["token"] == "local-session" else "other-student"
            data = {"userInfo": {"id": identity}}
        else:
            assert request.url.path == f"/eduvod/video/getFrontVideoList/{course}/1/15"
            data = {
                "current": 1,
                "hasNext": False,
                "items": [
                    {
                        "id": int(video),
                        "courseId": course,
                        "chapterId": chapter,
                        "title": "课程知识点",
                        "duration": 2710.125,
                        "courseDocument": "实时课件正文",
                        "summary": "实时考试摘要",
                    }
                ],
            }
        return httpx.Response(200, json={"success": True, "code": 20000, "data": data})

    def session_override():
        with factory() as session:
            yield session

    model = SampleBatchModel(
        lambda slot: {
            "stem": f"题目 {slot}",
            "explanation": "参考解析",
            "options": [{"label": item, "text": item} for item in "ABCD"],
            "indexes": [0],
            "points": ["一", "二", "三"],
            "scenario": "情境",
        }
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(practice_routes.router, prefix="/api/v1/practice")
    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_llm] = lambda: model
    base = "/api/v1/practice"
    headers = {"token": "local-session", "X-Student-Id": student}
    identity = {"studentId": student, "courseId": course}
    with (
        httpx.Client(
            base_url="https://www.mbz-edu.cn", transport=httpx.MockTransport(upstream)
        ) as source_client,
        TestClient(app) as client,
    ):
        # 仅替换外部传输层，路线、会话绑定、出题端口及 MySQL 均走实际实现。
        monkeypatch.setattr(
            practice_routes,
            "CourseSource",
            lambda _, token, cache, **kwargs: CourseSource(source_client, token, cache, **kwargs),
        )
        forbidden = client.get(
            f"{base}/available-videos", params=identity, headers={"token": "another-session"}
        )
        assert forbidden.status_code == 403
        listing = client.get(f"{base}/available-videos", params=identity, headers=headers)
        assert listing.status_code == 200
        assert listing.json()["data"]["videos"][0]["durationSeconds"] == 2710.125
        practice = client.post(
            f"{base}/start",
            headers=headers,
            json=identity
            | {
                "courseDocument": "实时课件正文",
                "videos": [{"videoId": video}],
            },
        )
        assert practice.status_code == 200
        paper = practice.json()["data"]
        assert len(paper["questions"]) == 14
        exam = client.post(f"{base}/chapter-exam", headers=headers, json=identity | {"chapterId": chapter})
        assert exam.status_code == 200
        exam_paper = exam.json()["data"]
        assert len(exam_paper["questions"]) == 26
        assert {question["videoId"] for question in exam_paper["questions"]} == {video}
        for current in (paper, exam_paper):
            practice_id = current["practiceId"]
            result = client.post(
                f"{base}/submit",
                headers=headers,
                json={
                    "practiceId": practice_id,
                    "answers": [{"questionId": current["questions"][0]["questionId"], "answer": [0]}],
                },
            )
            assert result.status_code == 200
            assert result.json()["data"]["correctCount"] == 1
            review = client.get(f"{base}/{practice_id}", headers=headers).json()["data"]
            assert review["status"] == "submitted"
            assert review["answers"][0]["answer"] == [0]
        for mode in ("practice", "chapter_exam"):
            history = client.get(
                f"{base}/history", headers=headers, params={"studentId": student, "sessionType": mode}
            )
            assert history.json()["data"]["total"] == 1
    assert upstream_paths.count(f"/eduvod/video/getFrontVideoList/{course}/1/15") == 1


def test_worker_takeover_reuses_checkpoint_and_finishes_original_paper(mysql_case, monkeypatch):
    factory, student, course, video, chapter = mysql_case
    queue = PracticeTasks(factory)
    task_id, submit_id = str(uuid4()), str(uuid4())
    base = "/api/v1/practice/jobs"
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(practice_routes.router, prefix="/api/v1/practice")
    model = SampleBatchModel(
        lambda slot: {
            "stem": f"题干 {slot}",
            "explanation": "解析",
            "options": [{"label": label, "text": label} for label in "ABCD"],
            "indexes": [0],
            "points": ["第一点", "第二点", "第三点"],
            "scenario": "场景",
        }
    )

    def use_session():
        with factory() as session:
            yield session

    app.dependency_overrides[get_session] = use_session
    app.dependency_overrides[get_llm] = lambda: model
    app.dependency_overrides[practice_routes.get_practice_identity] = lambda: (
        practice_routes.PracticeIdentity(student)
    )
    app.dependency_overrides[practice_routes.get_practice_tasks] = lambda: queue
    payload = {"studentId": student, "courseId": course, "chapterId": chapter}
    try:
        with TestClient(app) as client:
            for _ in range(2):
                response = client.post(
                    f"{base}/chapter-exam", headers={"Idempotency-Key": task_id}, json=payload
                )
                assert response.status_code == 202
                assert response.json()["data"]["taskId"] == task_id
            task = queue.claim()
            assert task["id"] == task_id

            def duplicate(_):
                return client.post(
                    f"{base}/chapter-exam", headers={"Idempotency-Key": str(uuid4())}, json=payload
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                for response in pool.map(duplicate, range(2)):
                    assert response.status_code == 202
                    assert response.json()["data"]["taskId"] == task_id
            current = client.get(f"{base}/current", params={"sessionType": "chapter_exam"})
            assert current.json()["data"]["taskId"] == task_id
            old_model = FakeLLMAdapter(["checkpoint"])
            messages = [{"role": "user", "content": "测试检查点"}]
            assert CheckpointModel(old_model, queue, task).chat(messages).content == "checkpoint"
            with factory.begin() as db:
                db.execute(
                    update(task_table)
                    .where(task_table.c.id == task_id)
                    .values(lease_until=datetime(2000, 1, 1))
                )
            replacement = queue.claim()
            assert replacement["id"] == task_id and replacement["claims"] == 2
            with pytest.raises(TaskLeaseLost):
                queue.finish(task, error={"code": 50000, "message": "旧进程"})
            new_model = FakeLLMAdapter()
            assert CheckpointModel(new_model, queue, replacement).chat(messages).content == "checkpoint"
            assert new_model.call_count == 0
            execute(queue, replacement, model, review=False)
            result = client.get(f"{base}/{task_id}").json()["data"]
            assert result["status"] == "succeeded"
            paper = result["result"]
            assert len(paper["questions"]) == 26
            assert all(question["referenceAnswer"] == {} for question in paper["questions"])
            queued = client.post(
                f"{base}/submit",
                headers={"Idempotency-Key": submit_id},
                json={
                    "practiceId": paper["practiceId"],
                    "answers": [{"questionId": paper["questions"][0]["questionId"], "answer": [0]}],
                },
            )
            assert queued.status_code == 202
            grading_task = queue.claim()
            with monkeypatch.context() as patch:
                def crash_before_finish(*args, **kwargs):
                    raise RuntimeError("simulated process exit after score commit")

                patch.setattr(queue, "finish", crash_before_finish)
                with pytest.raises(RuntimeError, match="after score commit"):
                    execute(queue, grading_task, model, review=False)
            with factory.begin() as db:
                db.execute(update(task_table).where(task_table.c.id == submit_id).values(
                    lease_until=datetime(2000, 1, 1)
                ))
            execute(queue, queue.claim(), model, review=False)
            submission = client.get(f"{base}/{submit_id}").json()["data"]
            assert submission["status"] == "succeeded"
            assert submission["result"]["correctCount"] == 1
    finally:
        with factory.begin() as db:
            db.execute(delete(task_table).where(task_table.c.id.in_([task_id, submit_id])))
