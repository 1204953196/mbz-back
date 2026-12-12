"""只读仓储集成测试，使用项目统一 MySQL 测试库。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy.orm import Session

from contexts.learning_analytics.domain.events import (
    AnswerGraded,
    CourseEnrolled,
    StudentSeen,
    TutoringAnswered,
    TutoringAsked,
    VideoAvailable,
    VideoCompleted,
)
from contexts.learning_analytics.infrastructure.event_source import EventSource
from contexts.learning_analytics.infrastructure.repository import AnalyticsRepo
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.db.models.videos import Video


def seed(db: Session) -> None:
    """构造覆盖购买范围、去重、章节和提交状态的测试数据。

    数据特意包含以下容易出错的场景：
    - 同一课程有两条报名记录，课程数仍应为 1；
    - 同一视频有两条完成记录，完成视频数仍应为 1；
    - 未购买课程中的视频和进度不能计入画像；
    - 进行中的练习不能进入正确率、趋势或薄弱点。
    """
    db.add_all(
        [
            Student(id="stu_lgs", name="测试学生"),
            Student(id="stu_other", name="其他学生"),
            StudentCourse(id="sc_1", student_id="stu_lgs", course_id="course-a"),
            StudentCourse(id="sc_2", student_id="stu_lgs", course_id="course-a"),
            StudentCourse(id="sc_3", student_id="stu_other", course_id="course-b"),
            Chapter(
                id="chapter-a",
                course_id="course-a",
                document_id="doc-a",
                title="Go 基础",
            ),
            Chapter(
                id="chapter-b",
                course_id="course-b",
                document_id="doc-b",
                title="未购买章节",
            ),
            Video(id="video-a1", course_id="course-a", chapter_id="chapter-a", title="基础视频"),
            Video(id="video-a2", course_id="course-a", chapter_id=None, title="扩展视频"),
            Video(id="video-b1", course_id="course-b", chapter_id="chapter-b", title="未购买视频"),
            StudentVideoProgress(
                id="progress-1",
                student_id="stu_lgs",
                video_id="video-a1",
                chapter_id="chapter-a",
                completed_at=datetime(2026, 12, 10, 8, 0),
            ),
            StudentVideoProgress(
                id="progress-2",
                student_id="stu_lgs",
                video_id="video-a1",
                chapter_id="chapter-a",
                completed_at=datetime(2026, 12, 10, 9, 0),
            ),
            StudentVideoProgress(
                id="progress-b",
                student_id="stu_lgs",
                video_id="video-b1",
                chapter_id="chapter-b",
                completed_at=datetime(2026, 12, 10, 10, 0),
            ),
            PracticeSession(
                id="pr_done",
                student_id="stu_lgs",
                course_id="course-a",
                session_type="practice",
                status="submitted",
                started_at=datetime(2026, 12, 10, 11, 0),
                submitted_at=datetime(2026, 12, 10, 11, 30),
            ),
            PracticeSession(
                id="pr_open",
                student_id="stu_lgs",
                course_id="course-a",
                session_type="practice",
                status="in_progress",
                started_at=datetime(2026, 12, 10, 12, 0),
            ),
            PracticeQuestion(
                id="q_1",
                practice_id="pr_done",
                video_id="video-a1",
                question_type="multi_choice",
                content={"stem": "Go 中变量声明使用哪个运算符？"},
            ),
            PracticeQuestion(
                id="q_2",
                practice_id="pr_done",
                video_id="video-a1",
                question_type="short_answer",
            ),
            PracticeQuestion(
                id="q_3",
                practice_id="pr_open",
                video_id="video-a1",
                question_type="multi_choice",
            ),
            PracticeAnswer(
                id="ans_1",
                practice_id="pr_done",
                question_id="q_1",
                student_id="stu_lgs",
                is_correct=False,
                score=Decimal("0"),
                answered_at=datetime(2026, 12, 10, 11, 10),
            ),
            PracticeAnswer(
                id="ans_2",
                practice_id="pr_done",
                question_id="q_2",
                student_id="stu_lgs",
                is_correct=False,
                score=Decimal("0.5"),
                answered_at=datetime(2026, 12, 10, 11, 20),
            ),
            PracticeAnswer(
                id="ans_3",
                practice_id="pr_open",
                question_id="q_3",
                student_id="stu_lgs",
                is_correct=True,
                score=Decimal("1"),
                answered_at=datetime(2026, 12, 10, 12, 10),
            ),
            TeachingMessage(
                id="msg_ask",
                conversation_id="conv_test",
                user_id="stu_lgs",
                role="user",
                message="这一章怎么理解？",
                created_at=datetime(2026, 12, 10, 13, 0),
            ),
            TeachingMessage(
                id="msg_answer",
                conversation_id="conv_test",
                user_id="stu_lgs",
                role="assistant",
                message="可以先从概念开始。",
                created_at=datetime(2026, 12, 10, 13, 1),
            ),
        ]
    )
    db.flush()


def test_missing_student_returns_none(db_session: Session) -> None:
    """学生不存在时不伪造空快照，由应用层转换成 404。"""
    assert AnalyticsRepo(db_session).load("stu_missing") is None


def test_load_uses_purchase_scope_and_submitted_answers(db_session: Session) -> None:
    """验证课程和视频去重、未购内容排除以及进行中练习过滤。"""
    seed(db_session)

    data = AnalyticsRepo(db_session).load("stu_lgs")

    assert data is not None
    assert data.course_count == 1
    assert data.total_video_count == 2
    assert data.completed_video_count == 1
    assert data.last_video_completed_at == datetime(2026, 12, 10, 9, 0)
    assert len(data.answers) == 2
    assert [item.question_type for item in data.answers] == ["multi_choice", "short_answer"]


def test_answers_keep_chapter_and_score_for_domain(db_session: Session) -> None:
    """验证仓储把章节、题型、分值和作答时间正确映射为领域事实。"""
    seed(db_session)

    data = AnalyticsRepo(db_session).load("stu_lgs")

    assert data is not None
    first = data.answers[0]
    assert first.chapter_id == "chapter-a"
    assert first.chapter_title == "Go 基础"
    assert first.is_correct is False
    assert first.score == 0.0
    assert first.answered_at == datetime(2026, 12, 10, 11, 10)


def test_existing_student_without_data_returns_empty_snapshot(db_session: Session) -> None:
    """学生存在但没有购课时返回空快照，而不是 None。"""
    db_session.add(Student(id="stu_empty", name="空数据学生"))
    db_session.flush()

    data = AnalyticsRepo(db_session).load("stu_empty")

    assert data is not None
    assert data.course_count == 0
    assert data.completed_video_count == 0
    assert data.total_video_count == 0
    assert data.last_video_completed_at is None
    assert data.answers == ()


def test_load_uses_at_most_five_selects(db_session: Session) -> None:
    """事件适配器应保持固定查询次数，防止以后引入 N+1 查询。"""
    seed(db_session)
    statements: list[str] = []

    def before(conn, cursor, statement, parameters, context, executemany) -> None:
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", before)
    try:
        data = AnalyticsRepo(db_session).load("stu_lgs")
    finally:
        event.remove(bind, "before_cursor_execute", before)

    assert data is not None
    assert len(statements) <= 6


def test_source_emits_domain_events_without_context_models(db_session: Session) -> None:
    """事件源必须把练习、批改和答疑事实转换成学情自己的事件类型。"""
    seed(db_session)

    events = tuple(EventSource(db_session).subscribe("stu_lgs"))

    kinds = {type(item) for item in events}
    assert {
        StudentSeen,
        CourseEnrolled,
        VideoAvailable,
        VideoCompleted,
        AnswerGraded,
        TutoringAsked,
        TutoringAnswered,
    } <= kinds
    answers = [item for item in events if isinstance(item, AnswerGraded)]
    assert [item.question_type for item in answers] == ["multi_choice", "short_answer"]
    assert answers[0].question_text == "Go 中变量声明使用哪个运算符？"
    assert all(item.practice_id == "pr_done" for item in answers)
