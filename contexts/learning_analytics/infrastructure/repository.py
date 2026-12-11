"""学情分析的只读数据库仓储。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.learning_analytics.domain.models import AnalyticsSnapshot, AnswerFact
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video


class AnalyticsRepo:
    """从共享表读取学生学习事实，不引用其他 context 的业务代码。"""

    def __init__(self, session: Session) -> None:
        self.db = session

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """读取一个学生的画像和作答事实。

        返回 None 表示学生在 students 表中不存在。学生存在但没有购课、视频
        或作答时返回空快照，后续领域函数会生成计数 0、指标 null 的报告。

        这里只执行 SELECT，不 flush、不 commit，也不修改其他模块维护的表。
        """
        try:
            exists = self.db.scalar(
                select(Student.id).where(Student.id == student_id).limit(1)
            )
            if exists is None:
                return None

            # 同一门课程可能出现重复同步记录，因此课程 ID 必须去重。
            courses = tuple(
                self.db.scalars(
                    select(StudentCourse.course_id)
                    .where(StudentCourse.student_id == student_id)
                    .distinct()
                )
            )
            total, done, last_done = self._videos(student_id, courses)
            answers = self._answers(student_id)
            return AnalyticsSnapshot(
                course_count=len(courses),
                completed_video_count=done,
                total_video_count=total,
                last_video_completed_at=last_done,
                answers=answers,
            )
        except SQLAlchemyError as exc:
            # 数据库异常不能把 SQL 细节暴露给接口调用方。
            raise InternalErrorException("学情数据查询失败，请稍后重试") from exc

    def _videos(
        self,
        student_id: str,
        courses: tuple[str, ...],
    ) -> tuple[int, int, datetime | None]:
        """统计已购课程范围内的不同视频和完成时间。

        必要条件：
        1. 视频属于该学生已购课程；
        2. 进度记录属于该学生；
        3. completed_at 非空才算完成。

        未购买课程中的视频和进度不进入画像。没有购课时直接返回三个零，
        避免发送不必要的 SQL。
        """
        if not courses:
            return 0, 0, None

        total = self.db.scalar(
            select(func.count(func.distinct(Video.id))).where(
                Video.course_id.in_(courses)
            )
        )
        done, last_done = self.db.execute(
            select(
                func.count(func.distinct(Video.id)),
                func.max(StudentVideoProgress.completed_at),
            )
            .select_from(Video)
            .join(
                StudentVideoProgress,
                and_(
                    StudentVideoProgress.video_id == Video.id,
                    StudentVideoProgress.student_id == student_id,
                ),
            )
            .where(
                Video.course_id.in_(courses),
                StudentVideoProgress.completed_at.is_not(None),
            )
        ).one()
        return int(total or 0), int(done or 0), last_done

    def _answers(self, student_id: str) -> tuple[AnswerFact, ...]:
        """读取已提交练习中的逐题结果及章节信息。

        统计只使用 status=submitted 且 submitted_at 非空的会话，形成双层
        防线，避免尚未最终提交或状态不一致的脏数据进入学情报告。

        video_id 和章节使用 outer join：
        - 没有来源视频的题目仍可进入整体正确率；
        - 没有 chapter_id 的作答会在领域函数中被趋势和薄弱点排除。
        """
        rows = self.db.execute(
            select(
                PracticeQuestion.question_type,
                PracticeAnswer.is_correct,
                PracticeAnswer.score,
                PracticeAnswer.answered_at,
                Video.chapter_id,
                Chapter.title,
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
        return tuple(
            AnswerFact(
                question_type=question_type,
                is_correct=bool(is_correct),
                score=float(score),
                answered_at=answered_at,
                chapter_id=chapter_id,
                chapter_title=title,
            )
            for question_type, is_correct, score, answered_at, chapter_id, title in rows
        )
