"""练习仓储。沿用组长维护的 ORM 与数据库事务。"""

from sqlalchemy import delete, exists, func, select
from sqlalchemy.orm import Session

from contexts.self_practice.domain.rules import DAILY_LIMITS
from shared.common.exception.base import DailyQuotaExceededException, NotFoundException
from shared.common.util.date_util import china_today_end_utc, china_today_start_utc, utcnow
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.student_video_progress import StudentVideoProgress
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video


class PracticeRepository:
    """集中负责查询、并发锁和持久化。"""

    def __init__(self, session: Session):
        self.session = session

    def course(self, student_id: str, course_id: str) -> Course:
        """仅允许读取学生已购的课程。"""
        purchased = exists().where(
            StudentCourse.student_id == student_id, StudentCourse.course_id == course_id
        )
        course = self.session.scalar(select(Course).where(Course.id == course_id, purchased))
        if course is None:
            raise NotFoundException("未找到该学生的已购课程")
        return course

    def videos(self, course_id: str, *, completed_by: str | None = None) -> list[Video]:
        """按课程读取已同步的文本元数据。练习以完成记录为准，考试不限。"""
        query = select(Video).where(Video.course_id == course_id)
        if completed_by is not None:
            completed = exists().where(
                StudentVideoProgress.student_id == completed_by,
                StudentVideoProgress.video_id == Video.id,
                StudentVideoProgress.completed_at.is_not(None),
            )
            query = query.where(completed)
        return list(self.session.scalars(query.order_by(Video.sort_order, Video.id)))

    def reserve(self, session: PracticeSession) -> None:
        """在学生行锁内计数并占用额度，提交后释放锁再调用模型。"""
        # 素材查询可能已经打开一致性读视图。先结束只读事务，再开始配额事务。
        self.session.rollback()
        now = utcnow()
        with self.session.begin():
            student = self.session.scalar(
                select(Student.id).where(Student.id == session.student_id).with_for_update()
            )
            if student is None:
                raise NotFoundException("学生不存在")
            count = self.session.scalar(
                select(func.count())
                .select_from(PracticeSession)
                .where(
                    PracticeSession.student_id == session.student_id,
                    PracticeSession.session_type == session.session_type,
                    PracticeSession.started_at >= china_today_start_utc(now),
                    PracticeSession.started_at < china_today_end_utc(now),
                )
            )
            if (count or 0) >= DAILY_LIMITS[session.session_type]:
                raise DailyQuotaExceededException()
            session.started_at = now
            self.session.add(session)

    def write_questions(self, practice: PracticeSession, rows: list[PracticeQuestion]) -> None:
        """原子写入题目和最终题量。"""
        with self.session.begin():
            practice.question_count = len(rows)
            self.session.add_all(rows)

    @staticmethod
    def new_session(**fields) -> PracticeSession:
        return PracticeSession(**fields)

    @staticmethod
    def new_question(**fields) -> PracticeQuestion:
        return PracticeQuestion(**fields)

    def store_answers(self, rows: list[dict]) -> None:
        self.session.add_all(PracticeAnswer(**row) for row in rows)

    def release(self, practice_id: str) -> None:
        """生成未完成时撤销占额。题目和计数处在同一事务中。"""
        self.session.rollback()
        with self.session.begin():
            self.session.execute(delete(PracticeSession).where(PracticeSession.id == practice_id))

    def owned(self, practice_id: str, student_id: str, *, lock: bool = False) -> PracticeSession:
        query = select(PracticeSession).where(
            PracticeSession.id == practice_id,
            PracticeSession.student_id == student_id,
        )
        if lock:
            query = query.with_for_update()
        practice = self.session.scalar(query)
        if practice is None or not practice.question_count:
            raise NotFoundException("练习记录不存在")
        return practice

    def questions(self, practice_id: str) -> list[PracticeQuestion]:
        rows = self.session.scalars(
            select(PracticeQuestion).where(PracticeQuestion.practice_id == practice_id)
        )
        # 现有 JSON 内保存题序，早期记录缺少题序时按创建时间与 ID 排列。
        return sorted(rows, key=lambda row: ((row.content or {}).get("_position", 0), row.created_at, row.id))

    def answers(self, practice_id: str) -> list[PracticeAnswer]:
        return list(
            self.session.scalars(select(PracticeAnswer).where(PracticeAnswer.practice_id == practice_id))
        )

    def history(self, student_id: str, mode: str | None, page: int, size: int) -> tuple[list, int]:
        query = select(PracticeSession).where(
            PracticeSession.student_id == student_id,
            PracticeSession.status == "submitted",
        )
        if mode:
            query = query.where(PracticeSession.session_type == mode)
        count = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = self.session.scalars(
            query.order_by(PracticeSession.submitted_at.desc(), PracticeSession.id)
            .offset((page - 1) * size)
            .limit(size)
        )
        return list(rows), count
