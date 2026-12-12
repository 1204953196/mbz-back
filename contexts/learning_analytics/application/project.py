"""把领域事件投影成学情统计所需的快照。

应用层只依赖事件端口和领域事件，不知道事件来自 MySQL、消息队列还是测试
代码。投影器按 event_id 幂等处理，重复投递不会重复累计。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from contexts.learning_analytics.domain.events import (
    AnalyticsEvent,
    AnswerGraded,
    CourseEnrolled,
    StudentSeen,
    TutoringAnswered,
    TutoringAsked,
    VideoAvailable,
    VideoCompleted,
)
from contexts.learning_analytics.domain.models import AnalyticsSnapshot, AnswerFact
from contexts.learning_analytics.domain.ports import AnalyticsEventPort


@dataclass(slots=True)
class ProjectionState:
    """消费者维护的最小投影状态。

    集合和字典天然完成去重：
    - courses：同一课程重复报名不会增加课程数；
    - videos：同一视频重复同步不会增加总数；
    - done：同一视频多次完成只记录；
    - answers：同一判分事件重复投递不会重复计入正确率。
    """

    seen: set[str] = field(default_factory=set)
    known: bool = False
    courses: set[str] = field(default_factory=set)
    videos: dict[str, str] = field(default_factory=dict)
    done: dict[str, datetime] = field(default_factory=dict)
    answers: dict[str, tuple[str, AnswerFact]] = field(default_factory=dict)
    asked: set[str] = field(default_factory=set)
    answered: set[str] = field(default_factory=set)
    last_tutoring_at: datetime | None = None


class AnalyticsProjector:
    """消费单个学生的事件并维护投影。

    projector 故意限制只接收一个 student_id 的事件。若事件源错投其他学生，
    立即抛 ValueError，避免静默污染学生画像。
    """

    def __init__(self, student_id: str) -> None:
        self.student_id = student_id
        self.state = ProjectionState()

    def handle(self, event: AnalyticsEvent) -> None:
        """处理一条事件。

        event_id 是幂等键。同一个事件无论被投递多少次，都只在第一次生效。
        """
        if event.student_id != self.student_id:
            raise ValueError("学情事件投递到了错误的学生投影")
        if event.event_id in self.state.seen:
            return
        self.state.seen.add(event.event_id)

        if isinstance(event, StudentSeen):
            self.state.known = True
        elif isinstance(event, CourseEnrolled):
            self.state.courses.add(event.course_id)
        elif isinstance(event, VideoAvailable):
            self.state.videos[event.video_id] = event.course_id
        elif isinstance(event, VideoCompleted):
            self.state.done[event.video_id] = max(
                event.completed_at,
                self.state.done.get(event.video_id, event.completed_at),
            )
        elif isinstance(event, AnswerGraded):
            self._answer(event)
        elif isinstance(event, TutoringAsked):
            self.state.asked.add(event.message_id)
            self.state.last_tutoring_at = self._later(
                self.state.last_tutoring_at,
                event.asked_at,
            )
        elif isinstance(event, TutoringAnswered):
            self.state.answered.add(event.message_id)
            self.state.last_tutoring_at = self._later(
                self.state.last_tutoring_at,
                event.answered_at,
            )

    def _answer(self, event: AnswerGraded) -> None:
        """保存一条已判分事实，并保留事件 ID 作为稳定排序的第二关键字。"""
        fact = AnswerFact(
            question_type=event.question_type,
            is_correct=event.is_correct,
            score=event.score,
            answered_at=event.answered_at,
            chapter_id=event.chapter_id,
            chapter_title=event.chapter_title,
            question_text=event.question_text,
            session_type=event.session_type,
        )
        self.state.answers[event.answer_id] = (event.event_id, fact)

    @staticmethod
    def _later(current: datetime | None, candidate: datetime) -> datetime:
        """返回较晚时间，供答疑活跃时间等后续扩展使用。"""
        return candidate if current is None else max(current, candidate)

    def snapshot(self) -> AnalyticsSnapshot | None:
        """把事件投影转换为领域统计快照。

        只有没有 StudentSeen 事件时才返回 None。学生已经存在但没有课程、
        视频、作答时，必须返回空快照，让画像计数得到 0、比率得到 null。
        """
        if not self.state.known:
            return None

        scoped_videos = {
            video_id
            for video_id, course_id in self.state.videos.items()
            if course_id in self.state.courses
        }
        completed = {
            video_id: completed_at
            for video_id, completed_at in self.state.done.items()
            if video_id in scoped_videos
        }
        ordered_answers = tuple(
            fact
            for _, fact in sorted(
                self.state.answers.values(),
                key=lambda item: (item[1].answered_at, item[0]),
            )
        )
        return AnalyticsSnapshot(
            course_count=len(self.state.courses),
            completed_video_count=len(completed),
            total_video_count=len(scoped_videos),
            last_video_completed_at=max(completed.values()) if completed else None,
            answers=ordered_answers,
        )


class ReadProjection:
    """订阅学生事件并读取最终投影。

    当前事件源通过 subscribe() 重放已有事实；换成真实消息总线时，只需替换
    AnalyticsEventPort 的实现。application、domain 和 interface 均不需要改。
    """

    def __init__(self, events: AnalyticsEventPort) -> None:
        self.events = events

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """消费该学生的全部事件并返回投影快照。"""
        projector = AnalyticsProjector(student_id)
        for event in self.events.subscribe(student_id):
            projector.handle(event)
        return projector.snapshot()
