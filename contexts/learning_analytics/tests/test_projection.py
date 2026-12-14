"""事件消费者与投影测试。

测试直接构造学情领域事件，不依赖数据库和上游上下文，用来证明重复投递、
事件乱序和答疑事件都能被消费者正确处理。
"""

from __future__ import annotations

from datetime import datetime

from contexts.learning_analytics.application.project import AnalyticsProjector
from contexts.learning_analytics.domain.events import (
    AnswerGraded,
    CourseEnrolled,
    StudentSeen,
    TutoringAnswered,
    TutoringAsked,
    VideoAvailable,
    VideoCompleted,
)


def test_projection_is_idempotent_and_scoped_to_purchased_courses() -> None:
    """重复事件不能重复计数，未购买课程的视频不能进入画像。"""
    student = "stu_events"
    projector = AnalyticsProjector(student)
    events = (
        StudentSeen("student", student),
        CourseEnrolled("course-a", student, "course-a"),
        VideoAvailable("video-a", student, "course-a", "video-a"),
        VideoAvailable("video-b", student, "course-b", "video-b"),
        VideoCompleted("done-a", student, "video-a", datetime(2026, 12, 10, 8, 0)),
        AnswerGraded(
            "answer-a",
            student,
            "practice-a",
            "answer-a",
            "multi_choice",
            False,
            0,
            datetime(2026, 12, 10, 9, 0),
            "chapter-a",
            "Go 基础",
        ),
    )
    for event in events + events:
        projector.handle(event)

    snapshot = projector.snapshot()

    assert snapshot is not None
    assert snapshot.course_count == 1
    assert snapshot.total_video_count == 1
    assert snapshot.completed_video_count == 1
    assert len(snapshot.answers) == 1


def test_projection_consumes_tutoring_events_without_changing_fr_metrics() -> None:
    """答疑事件会被消费和去重，但不擅自改变当前三个需求定义的统计结果。"""
    student = "stu_tutor"
    projector = AnalyticsProjector(student)
    projector.handle(StudentSeen("student", student))
    for event in (
        TutoringAsked(
            "ask",
            student,
            "conv-1",
            "msg-ask",
            datetime(2026, 12, 10, 10, 0),
        ),
        TutoringAnswered(
            "answer",
            student,
            "conv-1",
            "msg-answer",
            datetime(2026, 12, 10, 10, 1),
        ),
        TutoringAsked(
            "ask",
            student,
            "conv-1",
            "msg-ask",
            datetime(2026, 12, 10, 10, 0),
        ),
    ):
        projector.handle(event)

    snapshot = projector.snapshot()

    assert snapshot is not None
    assert projector.state.asked == {"msg-ask"}
    assert projector.state.answered == {"msg-answer"}
    assert projector.state.last_tutoring_at == datetime(2026, 12, 10, 10, 1)
    assert snapshot.answers == ()


def test_projection_rejects_event_for_another_student() -> None:
    """错误投递必须立即失败，避免污染另一个学生的画像。"""
    projector = AnalyticsProjector("student-a")

    try:
        projector.handle(StudentSeen("wrong", "student-b"))
    except ValueError as exc:
        assert "错误的学生" in str(exc)
    else:
        raise AssertionError("错误学生事件未被拒绝")
