"""在隔离 MySQL 库验证练习事务、配额与任务租约。

可用 ``mbz_test``（标准 pytest 夹具）或 ``mbz_practice_test``（独立隔离库）。
每个用例开始前会清空任务表，避免共享库里的历史任务被 ``claim`` 误取。

在仓库根目录运行（独立隔离库，关闭根 conftest）：

    python -m pytest --noconftest -q contexts/self_practice/tests/test_mysql_workflow.py
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier, Event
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
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.infrastructure.reviewer import QuestionReviewer
from contexts.exam_paper_generation.sample_model import SampleBatchModel, sample_rubric
from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.domain.ports import GradeResult, Question, QuestionPlan
from contexts.self_practice.infrastructure.course_source import CourseSource
from contexts.self_practice.infrastructure.graph_checkpoints import PracticeGraphSaver
from contexts.self_practice.infrastructure.repository import PracticeRepository
from contexts.self_practice.infrastructure.task_schema import checkpoints as checkpoint_table
from contexts.self_practice.infrastructure.task_schema import metadata as task_metadata
from contexts.self_practice.infrastructure.task_schema import tasks as task_table
from contexts.self_practice.infrastructure.task_store import PracticeTasks, TaskLeaseLost
from shared.common.exception.base import (
    ConflictException,
    DailyQuotaExceededException,
    GradingDegradedException,
    LLMInvalidOutputException,
    LLMUnavailableException,
)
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


def test_reserve_creates_student_placeholder_for_upstream_account(mysql_case):
    factory, *_ = mysql_case
    student = "203" + str(int(uuid4().hex[:12], 16)).zfill(15)
    practice_id = "pr_" + uuid4().hex
    try:
        with factory() as db:
            repo = PracticeRepository(db)
            repo.reserve(
                repo.new_session(
                    id=practice_id,
                    student_id=student,
                    course_id="course",
                    course_title="课程",
                    chapter_id="chapter",
                    session_type="practice",
                    video_ids=[],
                    status="in_progress",
                    question_count=0,
                )
            )
        with factory() as db:
            assert db.get(Student, student).name == "课程平台学员"
    finally:
        with factory.begin() as db:
            db.execute(delete(PracticeSession).where(PracticeSession.student_id == student))
            db.execute(delete(Student).where(Student.id == student))


def test_enqueue_creates_student_placeholder_for_upstream_account(mysql_case):
    factory, *_ = mysql_case
    student = "203" + str(int(uuid4().hex[:12], 16)).zfill(15)
    task_id = str(uuid4())
    try:
        PracticeTasks(factory).enqueue(
            task_id,
            student,
            "generate",
            {"action": "start"},
            {"mode": "practice", "course_id": "course", "chapter_id": "chapter"},
        )
        with factory() as db:
            assert db.get(Student, student).name == "课程平台学员"
    finally:
        with factory.begin() as db:
            db.execute(delete(task_table).where(task_table.c.id == task_id))
            db.execute(delete(Student).where(Student.id == student))


@pytest.mark.parametrize("mode", ["practice", "chapter_exam"])
@pytest.mark.parametrize("synced", [True, False])
def test_concurrent_enqueue_reuses_one_task_and_preserves_student(mysql_case, mode, synced):
    """同学员从多个标签页同时发卷，只创建一个任务，并保留已同步的姓名。"""
    factory, student, course, _, chapter = mysql_case
    if not synced:
        student = "203" + str(int(uuid4().hex[:12], 16)).zfill(15)
    queue = PracticeTasks(factory)
    payload = {"mode": mode, "course_id": course, "chapter_id": chapter}
    task_ids = [str(uuid4()) for _ in range(6)]
    start = Barrier(len(task_ids), timeout=10)

    def enqueue(task_id):
        start.wait()
        return queue.enqueue(task_id, student, "generate", payload, payload)["id"]

    try:
        with ThreadPoolExecutor(max_workers=len(task_ids)) as pool:
            results = list(pool.map(enqueue, task_ids))
        assert results[0] in task_ids and set(results) == {results[0]}
        with factory() as db:
            tasks = db.scalars(select(task_table.c.id).where(task_table.c.student_id == student))
            assert list(tasks) == [results[0]]
            assert db.get(Student, student).name == ("事务测试" if synced else "课程平台学员")
    finally:
        with factory.begin() as db:
            db.execute(delete(task_table).where(task_table.c.id.in_(task_ids)))
            if not synced:
                db.execute(delete(Student).where(Student.id == student))


def test_http_course_to_practice_and_exam_with_real_mysql(mysql_case, monkeypatch):
    """以真实路由和数据库验收课程素材、两类试卷、成绩与回顾。"""
    factory, student, course, video, chapter = mysql_case
    upstream_paths = []

    def upstream(request):
        upstream_paths.append(request.url.path)
        if request.url.path == "/educenter/member/getMemberInfo":
            identity = student if request.headers["token"] == "local-session" else "other-student"
            data = {"userInfo": {"id": identity}}
        elif request.url.path == "/eduservice/coursefront/getUsersCourseList/1/8":
            data = {
                "items": [{"courseId": course, "course": {"id": course, "title": "事务测试课程"}}],
                "pages": 1,
            }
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
            # 模拟首个审核节点中断。接管时必须恢复已校验的候选题及评分标准。
            chat = model.chat

            def interrupt_review(messages, **kwargs):
                if "items" in json.loads(messages[1]["content"]):
                    raise RuntimeError("interrupted during review")
                return chat(messages, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(model, "chat", interrupt_review)
                with pytest.raises(RuntimeError, match="interrupted during review"):
                    execute(queue, task, model)
            calls = model.call_count
            assert calls == 10
            binding = queue.reservation(task)
            saver = PracticeGraphSaver(queue, task)
            assert saver.thread_id == f"exam:{task_id}"
            config = {"configurable": {"thread_id": saver.thread_id}}
            graph = QuestionGenerationAdapter(model, checkpointer=saver, execution_id=task_id)._exam.compiled
            assert graph.get_state(config).next == ("review",)
            latest = saver.get_tuple(config)
            assert latest.parent_config == next(saver.list(config, before=latest.config)).config
            assert saver.get_tuple(latest.config).checkpoint["id"] == latest.checkpoint["id"]
            assert len(list(saver.list(config, filter={"source": "input"}))) == 1
            with pytest.raises(ValueError, match="根图"):
                saver.get_tuple({"configurable": {"thread_id": f"generation:{task_id}"}})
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
            with pytest.raises(TaskLeaseLost):
                saver.delete_thread(saver.thread_id)
            execute(PracticeTasks(factory), replacement, model)
            assert all("items" in json.loads(c["messages"][1]["content"]) for c in model.calls[calls:])
            result = client.get(f"{base}/{task_id}").json()["data"]
            assert result["status"] == "succeeded"
            paper = result["result"]
            assert paper["practiceId"] == binding["practice_id"]
            with factory() as db:
                assert db.scalar(select(checkpoint_table.c.task_id)) is None
                rows = PracticeRepository(db).questions(paper["practiceId"])
                assert rows[-1].content["_snapshot"]["rubric"] == sample_rubric()
                trace = rows[0].content["_snapshot"]["teaching"]
                assert trace["generator_model"] == "fake-model"
                assert "slot" not in trace and "focus" not in trace and len(trace["review_prompt"]) == 64
                assert trace["semantic_verified"] and trace["evidence_verified"]
                assert trace["source_refs"][0]["video_id"] == rows[0].video_id
                assert "source_refs" not in json.dumps(paper)
                assert "teaching" not in paper["questions"][0]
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
                    execute(queue, grading_task, model)
            with factory.begin() as db:
                db.execute(
                    update(task_table)
                    .where(task_table.c.id == submit_id)
                    .values(lease_until=datetime(2000, 1, 1))
                )
            execute(queue, queue.claim(), model)
            submission = client.get(f"{base}/{submit_id}").json()["data"]
            assert submission["status"] == "succeeded"
            assert submission["result"]["correctCount"] == 1
    finally:
        with factory.begin() as db:
            db.execute(delete(task_table).where(task_table.c.id.in_([task_id, submit_id])))


@pytest.mark.parametrize("mode", ["practice", "chapter_exam"])
def test_reviewed_paper_snapshot_and_dimension_commit(mysql_case, mode):
    factory, student, course, video, chapter = mysql_case
    code = "~~~python\n" + "answer = 0\n" * 15 + "~~~"
    with factory.begin() as db:
        source = db.get(Video, video)
        source.course_document = "仅练习正文\n" + code
        source.summary = "仅考试摘要\n" + code

    class Reviewer(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            items = json.loads(messages[1]["content"])["items"]
            reviews = [
                dict(id=item["id"], ok=True, focus_ok=True, level="综合", indexes=[0]) for item in items
            ]
            return (
                super()
                .chat(messages, **kwargs)
                .model_copy(update={"content": json.dumps({"reviews": reviews})})
            )

    writer = SampleBatchModel(
        lambda slot: dict(
            stem=f"问题{slot}",
            explanation="解析",
            options=[dict(label=x, text=x) for x in "ABCD"],
            indexes=[0],
            points=["甲", "乙", "丙"],
            scenario="工程师需要在预算内改进性能",
        )
    )
    reviewer = Reviewer()
    generation = QuestionGenerationAdapter(writer, reviewer=QuestionReviewer(reviewer))
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, StubGrading(), clean)
        paper = (
            service.start(student, course, [video], None)
            if mode == "practice"
            else service.exam(student, course, chapter, [])
        )
    pid = paper["practice_id"]
    assert len(paper["questions"]) == (15 if mode == "practice" else 27)
    assert not any("rubric" in q or q["reference_answer"] for q in paper["questions"])
    assert any("rubric" in call["messages"][1]["content"] for call in reviewer.calls)
    forbidden = "仅考试摘要" if mode == "practice" else "仅练习正文"
    assert all(forbidden not in c["messages"][1]["content"] for c in writer.calls)
    with factory.begin() as db:
        source = db.get(Video, video)
        source.course_document = source.summary = "已修改"
        rows = PracticeRepository(db).questions(pid)
        assert all(
            row.practice_id == pid and len(row.content["_snapshot"]["source_sha256"]) == 64 for row in rows
        )
        assert rows[-2].content["_snapshot"]["rubric"] == sample_rubric()
        snapshot = rows[-2].content["_snapshot"]
    values = dict(multi_choice=[0], short_answer="同义表述", scenario="替代方案", code_fill=["answer"])
    answers = [
        dict(question_id=q["question_id"], answer=values[q["question_type"]]) for q in paper["questions"]
    ]
    grade = dict(
        score=1,
        is_correct=True,
        feedback="合理",
        dimension_scores=[
            dict(name=d["name"], max_score=0.5, score=0.5, reason="满足") for d in sample_rubric()
        ],
    )
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, GradingAdapter(FakeLLMAdapter()), clean)
        with pytest.raises(GradingDegradedException):
            service.submit(student, pid, answers)
        assert not service.repo.answers(pid)

    class Grader(FakeLLMAdapter):
        def chat(self, messages, **options):
            response = super().chat(messages, **options)
            request = json.loads(messages[1]["content"])
            if "items" not in request:
                return response
            results = [
                dict(
                    slot=r["slot"],
                    decision="both",
                    first_reason="满足",
                    second_reason="满足",
                    feedback="合理",
                )
                for r in request["items"]
            ]
            return response.model_copy(update={"content": json.dumps({"grades": results})})

    model = Grader(default_response=json.dumps(grade))
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, GradingAdapter(model), clean)
        result = service.submit(student, pid, answers)
        assert result["total_score"] == 100 and model.call_count == 2
        assert all("dimension_scores" not in item for item in result["results"])
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, StubGrading(), clean)
        detail = service.detail(student, pid)
        assert detail["answers"][-2]["answer"] == "替代方案"
        assert detail["questions"][-2]["reference_answer"] == {"points": ["甲", "乙", "丙"]}
        assert service.history(student, mode, 1, 10)["total"] == 1
        stored = service.repo.questions(pid)[-2].content
        assert stored["_snapshot"] == snapshot
        assert stored["_dimension_scores"] == grade["dimension_scores"]
        assert stored["_grading_trace"]["model"] == "fake-model"
        assert len(stored["_grading_trace"]["prompt"]) == 64


def test_concurrent_submission_only_grades_once(mysql_case):
    factory, student, course, video, _ = mysql_case
    entered, release = Event(), Event()
    calls = []

    class SlowGrading(StubGrading):
        def grade(self, questions, answers):
            calls.append(1)
            entered.set()
            assert release.wait(5)
            return super().grade(questions, answers)

    with factory() as db:
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
        pid = service.start(student, course, [video], None)["practice_id"]

    def submit():
        with factory() as db:
            return PracticeService(PracticeRepository(db), StubGeneration(), SlowGrading(), str.strip).submit(
                student, pid, []
            )

    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(submit)
        assert entered.wait(5)
        try:
            with pytest.raises(ConflictException):
                submit()
        finally:
            release.set()
        assert task.result()["total_score"] == 100
    assert calls == [1]


def test_quota_china_midnight_and_generation_rollback(mysql_case, monkeypatch):
    factory, student, course, video, chapter = mysql_case
    now = datetime(2026, 12, 11, 15, 59, 59)
    monkeypatch.setattr("contexts.self_practice.infrastructure.repository.utcnow", lambda: now)
    with factory() as db:
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
        service.exam(student, course, chapter, [])
        with pytest.raises(DailyQuotaExceededException):
            service.exam(student, course, chapter, [])
        now = datetime(2026, 12, 11, 16)
        service.exam(student, course, chapter, [])
        with pytest.raises(DailyQuotaExceededException):
            service.exam(student, course, chapter, [])

        # 在题目已写入、事务尚未提交时注入异常，确认题目与额度同时撤回。
        def fail_after_flush(session, flush_context):
            if any(isinstance(obj, PracticeQuestion) for obj in session.new):
                raise RuntimeError("paper storage failure")

        from sqlalchemy import event

        event.listen(db, "after_flush", fail_after_flush)
        try:
            with pytest.raises(RuntimeError, match="paper storage failure"):
                service.start(student, course, [video], None)
        finally:
            event.remove(db, "after_flush", fail_after_flush)
        assert (
            db.scalar(
                select(func.count())
                .select_from(PracticeSession)
                .where(PracticeSession.student_id == student, PracticeSession.session_type == "practice")
            )
            == 0
        )
        assert (
            db.scalar(
                select(func.count()).select_from(PracticeQuestion).where(PracticeQuestion.video_id == video)
            )
            == 2
        )
        service.start(student, course, [video], None)


def test_commit_failure_leaves_unsubmitted_paper_and_allows_retry(mysql_case, monkeypatch):
    factory, student, course, video, _ = mysql_case
    with factory() as db:
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
        pid = service.start(student, course, [video], None)["practice_id"]
        original = PracticeRepository.store_answers

        def fail(repo, rows):
            original(repo, rows)
            repo.session.flush()
            raise RuntimeError("score storage failure")

        with monkeypatch.context() as patch:
            patch.setattr(PracticeRepository, "store_answers", fail)
            with pytest.raises(RuntimeError, match="score storage failure"):
                service.submit(student, pid, [])
    with factory() as db:
        assert db.get(PracticeSession, pid).status == "in_progress"
        assert not PracticeRepository(db).answers(pid)
    with factory() as db:
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), str.strip)
        assert service.submit(student, pid, [])["total_score"] == 100


class ReviewOutage(SampleBatchModel):
    def __init__(self):
        super().__init__(
            lambda slot: dict(
                stem=f"问题{slot}",
                explanation="理由",
                options=[dict(label=x, text=x) for x in "ABCD"],
                indexes=[0],
                points=["甲", "乙", "丙"],
                scenario="运维值班遇到超时，需在十分钟内恢复",
            )
        )

    def chat(self, messages, **kwargs):
        if "items" in json.loads(messages[1]["content"]):
            raise LLMUnavailableException()
        return super().chat(messages, **kwargs)


def test_degraded_review_visible_on_original_and_retrieved_paper(mysql_case):
    factory, student, course, video, _ = mysql_case
    writer = ReviewOutage()
    generation = QuestionGenerationAdapter(writer, reviewer=QuestionReviewer(writer))
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, GradingAdapter(writer), clean)
        paper = service.start(student, course, [video], None)
        pid = paper["practice_id"]
        assert len(paper["questions"]) == 14 and all(q["review_degraded"] for q in paper["questions"])
        service.submit(student, pid, [])
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, GradingAdapter(writer), clean)
        assert all(q["review_degraded"] for q in service.detail(student, pid)["questions"])
        assert all(row.content["_snapshot"]["session_review_degraded"] for row in service.repo.questions(pid))


def test_exam_review_outage_is_terminal_and_refunds_task_reservation(mysql_case):
    factory, student, course, video, chapter = mysql_case
    queue = PracticeTasks(factory)
    payload = dict(
        student_id=student,
        course_id=course,
        chapter_id=chapter,
        course_title="课程",
        mode="chapter_exam",
        materials=[dict(videoId=video, title="标题", summary="摘要")],
    )
    task_id = str(uuid4())
    queue.enqueue(task_id, student, "generate", payload, payload)
    other = {**payload, "chapter_id": "other"}
    with pytest.raises(ConflictException, match="其他章节"):
        queue.enqueue(str(uuid4()), student, "generate", other, other)
    execute(queue, queue.claim(), ReviewOutage())
    result = queue.read(task_id, student)
    assert result["status"] == "failed" and "审核服务暂不可用" in result["error"]["message"]
    assert result["result"] is None
    assert queue.enqueue(task_id, student, "generate", payload, payload)["status"] == "failed"
    assert queue.claim() is None
    with factory() as db:
        assert db.scalar(select(PracticeSession).where(PracticeSession.student_id == student)) is None
        service = PracticeService(PracticeRepository(db), StubGeneration(), StubGrading(), clean)
        assert service.exam(student, course, chapter, [])["questions"]


def _take_over(factory, task):
    with factory.begin() as db:
        db.execute(
            update(task_table).where(task_table.c.id == task["id"]).values(lease_until=datetime(2000, 1, 1))
        )
    replacement = PracticeTasks(factory).claim()
    assert replacement["id"] == task["id"] and replacement["lease_token"] != task["lease_token"]
    return replacement


def _question(slot):
    return dict(
        stem=f"问题{slot}",
        explanation="解析",
        options=[dict(label=x, text=x) for x in "ABCD"],
        indexes=[0],
        points=["甲", "乙", "丙"],
        scenario="工程师需要在预算内改进性能",
    )


def test_practice_recovers_finished_batches_after_interruption(mysql_case, monkeypatch):
    monkeypatch.setenv("MBZ_GENERATION_OUTPUT_TOKENS", "3000")
    monkeypatch.setenv("MBZ_GENERATION_CONCURRENCY", "1")
    factory, student, course, video, chapter = mysql_case
    queue = PracticeTasks(factory)
    payload = dict(
        student_id=student,
        course_id=course,
        chapter_id=chapter,
        course_title="课程",
        mode="practice",
        materials=[dict(videoId=video, courseDocument="正文")],
    )
    task_id = str(uuid4())
    queue.enqueue(task_id, student, "generate", payload, payload)
    task = queue.claim()

    class Interrupted(SampleBatchModel):
        def __init__(self):
            super().__init__(_question)
            self.generation_calls = 0

        def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            if "count" in payload:
                self.generation_calls += 1
                if self.generation_calls == 4:
                    raise RuntimeError("fourth batch stopped")
            return super().chat(messages, **kwargs)

    with pytest.raises(RuntimeError, match="fourth batch stopped"):
        execute(queue, task, Interrupted())
    saver = PracticeGraphSaver(queue, task)
    assert saver.thread_id == f"generation:{task_id}"
    checkpoint = saver.get_tuple({"configurable": {"thread_id": saver.thread_id}})
    assert len([w for w in checkpoint.pending_writes if w[1] == "__return__"]) == 3
    pid = queue.reservation(task)["practice_id"]
    assert pid != saver.thread_id

    class ResumedModel(SampleBatchModel):
        def chat(self, messages, **kwargs):
            payload = json.loads(messages[1]["content"])
            for item in payload.get("items", []):
                self._answers[item["stem"]] = [0]
            return super().chat(messages, **kwargs)

    monkeypatch.setenv("MBZ_GENERATION_OUTPUT_TOKENS", "5120")
    monkeypatch.setenv("MBZ_GENERATION_CONCURRENCY", "3")
    fresh_model = ResumedModel(_question)
    execute(PracticeTasks(factory), _take_over(factory, task), fresh_model)
    requests = [json.loads(call["messages"][1]["content"]) for call in fresh_model.calls]
    assert all("slots" not in request for request in requests)
    assert any("count" in request for request in requests)
    paper = queue.read(task_id, student)["result"]
    assert paper["practiceId"] == pid
    assert len(paper["questions"]) == 14
    with factory() as db:
        assert db.scalar(select(checkpoint_table.c.task_id)) is None
        assert PracticeRepository(db).questions(pid)[10].content["_snapshot"]["rubric"] == sample_rubric()


def test_provider_402_releases_generation_and_allows_original_submission_retry(mysql_case, monkeypatch):
    import httpx

    from shared.common.exception.base import LLMUnavailableException

    class Blocked(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            super().chat(messages, **kwargs)
            try:
                httpx.Response(402, request=httpx.Request("POST", "https://example.test")).raise_for_status()
            except httpx.HTTPStatusError as error:
                raise LLMUnavailableException("private billing details") from error

    monkeypatch.setenv("MBZ_GENERATION_CONCURRENCY", "1")
    monkeypatch.setenv("MBZ_GRADING_CONCURRENCY", "1")
    factory, student, course, video, chapter = mysql_case
    queue = PracticeTasks(factory)

    def run(operation, payload, model):
        key = str(uuid4())
        queue.enqueue(key, student, operation, payload, payload)
        execute(queue, queue.claim(), model)
        return queue.read(key, student)

    generation = dict(
        student_id=student,
        course_id=course,
        chapter_id=chapter,
        course_title="课程",
        mode="practice",
        materials=[dict(videoId=video, courseDocument="正文")],
    )
    blocked = Blocked()
    failed = run("generate", generation, blocked)
    assert failed["error"]["code"] == 50001 and "private" not in str(failed)
    assert blocked.call_count == 1
    with factory() as db:
        assert db.scalar(select(PracticeSession.id).where(PracticeSession.student_id == student)) is None
    paper = run("generate", generation, SampleBatchModel(_question))["result"]
    pid = paper["practiceId"]
    answers = [dict(question_id=q["questionId"], answer="作答") for q in paper["questions"][10:]]
    submission = dict(practice_id=pid, answers=answers)
    failed = run("submit", submission, blocked)
    assert failed["error"]["code"] == 50001 and blocked.call_count == 2
    with factory() as db:
        assert db.get(PracticeSession, pid).status == "in_progress"
        assert not PracticeRepository(db).answers(pid)
        assert db.scalar(select(checkpoint_table.c.task_id)) is None
    good = dict(decision="first", first_reason="已说明", second_reason="未推导", feedback="部分正确")
    submitted = run("submit", submission, FakeLLMAdapter(default_response=json.dumps(good)))
    assert submitted["result"]["totalScore"] == 14.5
    with factory() as db:
        assert db.get(PracticeSession, pid).status == "submitted"
        assert len(PracticeRepository(db).answers(pid)) == 14


def test_grading_resumes_per_batch_and_reuses_completed_graph_before_commit(mysql_case, monkeypatch):
    factory, student, course, video, _ = mysql_case
    monkeypatch.setenv("MBZ_GRADING_CONCURRENCY", "1")
    generation = QuestionGenerationAdapter(SampleBatchModel(_question))
    with factory() as db:
        service = PracticeService(PracticeRepository(db), generation, StubGrading(), clean)
        paper = service.start(student, course, [video], None)
    pid = paper["practice_id"]
    answers = [dict(question_id=q["question_id"], answer="回答") for q in paper["questions"][10:14]]
    payload = dict(practice_id=pid, answers=answers)
    queue = PracticeTasks(factory)
    task_id = str(uuid4())
    queue.enqueue(task_id, student, "submit", payload, payload)
    task = queue.claim()
    dimensions = [dict(name=d["name"], max_score=0.5, score=0.5, reason="满足") for d in sample_rubric()]
    grade = json.dumps(dict(score=1, is_correct=True, feedback="合理", dimension_scores=dimensions))

    class InterruptedGrader(FakeLLMAdapter):
        def chat(self, *args, **kwargs):
            if self.call_count:
                raise RuntimeError("fourth answer stopped")
            response = super().chat(*args, **kwargs)
            grades = [
                dict(slot=i, decision="both", first_reason="满足", second_reason="满足", feedback="合理")
                for i in range(3)
            ]
            return response.model_copy(update={"content": json.dumps({"grades": grades})})

    with pytest.raises(RuntimeError, match="fourth answer stopped"):
        execute(queue, task, InterruptedGrader(default_response=grade))
    saver = PracticeGraphSaver(queue, task)
    config = {"configurable": {"thread_id": f"grading:{task_id}"}}
    assert saver.get_tuple(config).checkpoint["channel_values"]["subjective"] == [13]

    def stop_before_commit(*args, **kwargs):
        raise RuntimeError("before score commit")

    replacement = _take_over(factory, task)
    resumed = FakeLLMAdapter([grade])
    with monkeypatch.context() as patch:
        patch.setattr(PracticeRepository, "store_answers", stop_before_commit)
        with pytest.raises(RuntimeError, match="before score commit"):
            execute(PracticeTasks(factory), replacement, resumed)
    assert resumed.call_count == 1
    last_question = json.loads(resumed.last_messages[1]["content"])["question"]
    assert last_question["stem"] == paper["questions"][13]["stem"]
    assert "question_id" not in last_question and "video_id" not in last_question
    with factory() as db:
        assert not PracticeRepository(db).answers(pid)
    last_model = FakeLLMAdapter()
    execute(PracticeTasks(factory), _take_over(factory, replacement), last_model)
    assert last_model.call_count == 0
    assert queue.read(task_id, student)["result"]["correctCount"] == 4
    with factory() as db:
        assert db.scalar(select(checkpoint_table.c.task_id)) is None
        rows = PracticeRepository(db).questions(pid)
        assert [row.content["_dimension_scores"] for row in rows[10:14]] == [dimensions] * 4
        assert len(PracticeRepository(db).answers(pid)) == len(rows)


def test_bound_generation_survives_reclamation_and_takeover(mysql_case, monkeypatch):
    factory, student, course, video, chapter = mysql_case
    queue = PracticeTasks(factory)
    task_id = str(uuid4())
    payload = dict(
        student_id=student,
        course_id=course,
        chapter_id=chapter,
        course_title="教材",
        mode="practice",
        materials=[dict(videoId=video, courseDocument="正文")],
    )
    queue.enqueue(task_id, student, "generate", payload, payload)
    task = queue.claim()

    def stop(slot):
        raise RuntimeError("worker exit")

    with pytest.raises(RuntimeError, match="worker exit"):
        execute(queue, task, SampleBatchModel(stop))
    pid = queue.reservation(task)["practice_id"]
    clock = "contexts.self_practice.infrastructure.repository.utcnow"
    now = datetime(2026, 12, 12, 5)
    monkeypatch.setattr(clock, lambda: now)
    with factory.begin() as db:
        db.get(PracticeSession, pid).started_at = datetime(2026, 12, 12, 4)
        db.execute(
            update(task_table).where(task_table.c.id == task_id).values(lease_until=datetime(2000, 1, 1))
        )
    with factory() as db:
        repo = PracticeRepository(db)
        service = PracticeService(repo, StubGeneration(), StubGrading(), clean)
        service.start(student, course, [video], None)
        assert db.get(PracticeSession, pid).question_count == 0
        with pytest.raises(DailyQuotaExceededException):
            repo.check_quota(student, "practice")
    replacement = queue.claim()
    execute(queue, replacement, SampleBatchModel(_question))
    assert queue.read(task_id, student)["result"]["practiceId"] == pid


def test_parallel_claims_have_one_winner_per_job(mysql_case):
    factory, student, *_ = mysql_case
    queue = PracticeTasks(factory)
    ids = {str(uuid4()) for _ in range(32)}
    for identifier in ids:
        queue.enqueue(identifier, student, "submit", {}, {})
    start = Barrier(8, timeout=10)

    def consume(_):
        start.wait()
        claimed = []
        while (task := queue.claim()) is not None:
            claimed.append(task["id"])
            queue.finish(task, result={"done": True})
        return claimed

    with ThreadPoolExecutor(max_workers=8) as pool:
        collected = [item for group in pool.map(consume, range(8)) for item in group]
    assert len(collected) == len(ids) and set(collected) == ids
    assert all(queue.read(key, student)["status"] == "succeeded" for key in ids)


def test_capacity_shared_by_generation_review_with_grade_reserve(mysql_case, monkeypatch):
    from contexts.self_practice.infrastructure.capacity import permit
    from shared.common.exception.base import ConflictException

    factory, *_ = mysql_case
    with factory() as session:
        bind = session.get_bind()
    monkeypatch.setenv("MBZ_PRACTICE_GENERATE_LIMIT", "1")
    monkeypatch.setenv("MBZ_PRACTICE_GRADE_LIMIT", "1")
    with (
        permit(bind, "generate"),
        permit(bind, "grade"),
        pytest.raises(ConflictException),
        permit(bind, "review", timeout=0),
    ):
        pytest.fail("容量已满")
    with pytest.raises(RuntimeError), permit(bind, "review"):
        raise RuntimeError("模型中断")
    with permit(bind, "generate", timeout=0):
        pass


def test_pending_writes_before_parent_are_hidden_and_published_atomically(mysql_case):
    from langgraph.checkpoint.base import empty_checkpoint

    factory, student, *_ = mysql_case
    queue = PracticeTasks(factory)
    queue.enqueue(str(uuid4()), student, "submit", {}, {})
    task = queue.claim()
    saver = PracticeGraphSaver(queue, task)
    root = {"configurable": {"thread_id": saver.thread_id}}
    checkpoint = empty_checkpoint()
    cfg = saver._config(checkpoint["id"])
    saver.put_writes(cfg, [("answer", 1)], "first")
    saver.put_writes(cfg, [("answer", 2)], "second")
    saver.put_writes(cfg, [("answer", 9)], "first")
    assert saver.get_tuple(root) is None
    assert saver.get_tuple(cfg) is None
    saver.put(root, checkpoint, {}, {})
    saver.put_writes(cfg, [("answer", 3)], "third")
    assert saver.get_tuple(root).pending_writes == [
        ("first", "answer", 1),
        ("second", "answer", 2),
        ("third", "answer", 3),
    ]
    saver.put_writes(saver._config(empty_checkpoint()["id"]), [("answer", 4)], "later")
    assert len(list(saver.list(root))) == 1
    saver.delete_thread(saver.thread_id)
    with factory() as db:
        assert db.scalar(select(checkpoint_table.c.task_id)) is None


def test_short_practice_fails_without_pool_instead_of_issuing_short_paper(mysql_case):
    factory, student, course, video, chapter = mysql_case
    with factory.begin() as db:
        db.get(Video, video).course_document = "教材正文关于课程实践的基本概念。"

    class DropOneChoice(SampleBatchModel):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            payload = json.loads(messages[1]["content"])
            if "count" in payload and payload.get("kind") == "multi_choice":
                data = json.loads(result.content)
                data["questions"] = data["questions"][:-1]
                return result.model_copy(update={"content": json.dumps(data)})
            return result

    model = DropOneChoice(_question)
    with factory() as db:
        service = PracticeService(
            PracticeRepository(db), QuestionGenerationAdapter(model), StubGrading(), clean
        )
        with pytest.raises(LLMInvalidOutputException, match="题目数量不足"):
            service.start(student, course, [video], None)
    with factory() as db:
        assert db.scalar(
            select(func.count()).select_from(PracticeSession).where(PracticeSession.student_id == student)
        ) == 0
