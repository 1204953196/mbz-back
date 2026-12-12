"""学情事件订阅的数据库适配器。

当前项目还没有统一消息总线，因此这里把上游已经持久化的事实转换成学情模块
自己的领域事件，作为可替换的兼容事件源。未来接入真实事件总线时，新增一个
实现 AnalyticsEventPort 的 adapter 即可，application 和 API 无需修改。

适配器只执行 SELECT，不读取或修改其他 context 的业务对象，也不写上游表。
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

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
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.db.models.videos import Video


def _stem(content: object) -> str | None:
    """从题目 JSON 中提取不含答案的题干，并限制传给归因链的长度。"""
    if not isinstance(content, dict):
        return None
    value = content.get("stem")
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text[:160] or None


class EventSource:
    """把数据库事实重放为学情领域事件。"""

    def __init__(self, session: Session) -> None:
        self.db = session

    def subscribe(self, student_id: str) -> Iterable[AnalyticsEvent]:
        """订阅一个学生的事件。

        现有实现一次性读取当前事实并返回事件序列；真实消息总线 adapter 可以
        用同样的 subscribe 签名改成持续投递。数据库异常统一转换为项目语义
        异常，不把 SQL 细节暴露给 API。
        """
        try:
            return self._events(student_id)
        except SQLAlchemyError as exc:
            raise InternalErrorException("学情事件读取失败，请稍后重试") from exc

    def _events(self, student_id: str) -> tuple[AnalyticsEvent, ...]:
        """按稳定顺序生成事件，确保相同数据每次投影结果一致。"""
        exists = self.db.scalar(
            select(Student.id).where(Student.id == student_id).limit(1)
        )
        if exists is None:
            return ()

        events: list[AnalyticsEvent] = [
            StudentSeen(event_id=f"student:{student_id}", student_id=student_id)
        ]
        courses = tuple(
            self.db.scalars(
                select(StudentCourse.course_id)
                .where(StudentCourse.student_id == student_id)
                .distinct()
                .order_by(StudentCourse.course_id)
            )
        )
        events.extend(
            CourseEnrolled(
                event_id=f"course:{student_id}:{course_id}",
                student_id=student_id,
                course_id=course_id,
            )
            for course_id in courses
        )
        if courses:
            events.extend(self._videos(student_id, courses))
        events.extend(self._answers(student_id))
        events.extend(self._tutoring(student_id))
        return tuple(events)

    def _videos(
        self,
        student_id: str,
        courses: tuple[str, ...],
    ) -> list[AnalyticsEvent]:
        """生成已购课程的视频目录与完成事件。"""
        events: list[AnalyticsEvent] = []
        rows = self.db.execute(
            select(Video.id, Video.course_id)
            .where(Video.course_id.in_(courses))
            .order_by(Video.course_id, Video.id)
        )
        for video_id, course_id in rows:
            events.append(
                VideoAvailable(
                    event_id=f"video:{student_id}:{video_id}",
                    student_id=student_id,
                    course_id=course_id,
                    video_id=video_id,
                )
            )

        progress = self.db.execute(
            select(
                StudentVideoProgress.id,
                Video.id,
                StudentVideoProgress.completed_at,
            )
            .select_from(Video)
            .join(
                StudentVideoProgress,
                StudentVideoProgress.video_id == Video.id,
            )
            .where(
                StudentVideoProgress.student_id == student_id,
                Video.course_id.in_(courses),
                StudentVideoProgress.completed_at.is_not(None),
            )
            .order_by(StudentVideoProgress.completed_at, StudentVideoProgress.id)
        )
        for progress_id, video_id, completed_at in progress:
            events.append(
                VideoCompleted(
                    event_id=f"progress:{progress_id}",
                    student_id=student_id,
                    video_id=video_id,
                    completed_at=completed_at,
                )
            )
        return events

    def _answers(self, student_id: str) -> list[AnalyticsEvent]:
        """只把已提交练习中的已判分结果转换为 AnswerGraded 事件。"""
        rows = self.db.execute(
            select(
                PracticeAnswer.id,
                PracticeAnswer.practice_id,
                PracticeSession.session_type,
                PracticeQuestion.question_type,
                PracticeAnswer.is_correct,
                PracticeAnswer.score,
                PracticeAnswer.answered_at,
                Video.chapter_id,
                Chapter.title,
                PracticeQuestion.content,
            )
            .join(
                PracticeSession,
                PracticeAnswer.practice_id == PracticeSession.id,
            )
            .join(
                PracticeQuestion,
                PracticeAnswer.question_id == PracticeQuestion.id,
            )
            .outerjoin(Video, PracticeQuestion.video_id == Video.id)
            .outerjoin(Chapter, Video.chapter_id == Chapter.id)
            .where(
                PracticeAnswer.student_id == student_id,
                PracticeSession.student_id == student_id,
                PracticeSession.status == "submitted",
                PracticeSession.submitted_at.is_not(None),
            )
            .order_by(PracticeAnswer.answered_at, PracticeAnswer.id)
        )
        return [
            AnswerGraded(
                event_id=f"answer:{answer_id}",
                student_id=student_id,
                practice_id=practice_id,
                answer_id=answer_id,
                session_type=session_type,
                question_type=question_type,
                is_correct=bool(is_correct),
                score=float(score),
                answered_at=answered_at,
                chapter_id=chapter_id,
                chapter_title=title,
                question_text=_stem(content),
            )
            for (
                answer_id,
                practice_id,
                session_type,
                question_type,
                is_correct,
                score,
                answered_at,
                chapter_id,
                title,
                content,
            ) in rows
        ]

    def _tutoring(self, student_id: str) -> list[AnalyticsEvent]:
        """把助教问答转换为答疑事件。

        当前 FR-022~FR-024 不直接使用答疑次数，但下游消费者保留这些事件，
        后续增加学习投入度或答疑活跃度时无需再改事件端口。
        """
        rows = self.db.execute(
            select(
                TeachingMessage.id,
                TeachingMessage.conversation_id,
                TeachingMessage.role,
                TeachingMessage.created_at,
            )
            .where(TeachingMessage.user_id == student_id)
            .order_by(TeachingMessage.created_at, TeachingMessage.id)
        )
        events: list[AnalyticsEvent] = []
        for message_id, conversation_id, role, created_at in rows:
            if role == "user":
                events.append(
                    TutoringAsked(
                        event_id=f"tutoring-asked:{message_id}",
                        student_id=student_id,
                        conversation_id=conversation_id,
                        message_id=message_id,
                        asked_at=created_at,
                    )
                )
            elif role == "assistant":
                events.append(
                    TutoringAnswered(
                        event_id=f"tutoring-answered:{message_id}",
                        student_id=student_id,
                        conversation_id=conversation_id,
                        message_id=message_id,
                        answered_at=created_at,
                    )
                )
        return events
