"""练习仓储。沿用组长维护的 ORM 与数据库事务。"""

import json
from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from os import getenv
from pathlib import Path

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from contexts.self_practice.domain.rules import DAILY_LIMITS
from contexts.self_practice.infrastructure.task_schema import checkpoints, tasks
from contexts.self_practice.infrastructure.task_store import PracticeTasks
from shared.common.exception.base import ConflictException, DailyQuotaExceededException, NotFoundException
from shared.common.util.date_util import china_today_end_utc, china_today_start_utc, utcnow
from shared.common.util.id_util import new_id
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.practice_answers import PracticeAnswer
from shared.infrastructure.db.models.practice_questions import PracticeQuestion
from shared.infrastructure.db.models.practice_sessions import PracticeSession
from shared.infrastructure.db.models.question_pool import QuestionPool
from shared.infrastructure.db.models.student_courses import StudentCourse
from shared.infrastructure.db.models.students import Student
from shared.infrastructure.db.models.videos import Video


class PracticeRepository:
    """集中负责查询、并发锁和持久化。"""

    def __init__(
        self,
        session: Session,
        *,
        guard: Callable[[Session], None] | None = None,
        on_reserve: Callable[[Session, str], None] | None = None,
    ):
        self.session = session
        self.guard = guard
        self.on_reserve = on_reserve

    def course(self, student_id: str, course_id: str) -> Course:
        """仅允许读取学生已购的课程。"""
        purchased = exists().where(
            StudentCourse.student_id == student_id, StudentCourse.course_id == course_id
        )
        course = self.session.scalar(select(Course).where(Course.id == course_id, purchased))
        if course is None:
            raise NotFoundException("未找到该学生的已购课程")
        return course

    def videos(self, course_id: str) -> list[Video]:
        """按课程读取本地同步的课件文本与来源元数据。"""
        query = select(Video).where(Video.course_id == course_id)
        return list(self.session.scalars(query.order_by(Video.sort_order, Video.id)))

    def save_pool(self, course_id: str, chapter_id: str, rows: list[dict]) -> None:
        """保存已审核的候选题，按 fingerprint 去重。"""
        if not rows:
            return
        values = [
            {"id": new_id("qp"), "course_id": course_id, "chapter_id": chapter_id, **row}
            for row in rows
        ]
        with self.session.begin():
            statement = mysql_insert(QuestionPool).values(values)
            statement = statement.on_duplicate_key_update(id=QuestionPool.id)
            self.session.execute(statement)

    def take_pool(
        self,
        course_id: str,
        chapter_id: str,
        question_type: str,
        count: int,
        exclude: set[str],
        *,
        require_semantic: bool,
    ) -> list[dict]:
        """随机抽取候选题，只排除本卷已有 fingerprint；不按学生历史过滤。"""
        if count <= 0:
            return []
        query = select(QuestionPool).where(
            QuestionPool.course_id == course_id,
            QuestionPool.chapter_id == chapter_id,
            QuestionPool.question_type == question_type,
            QuestionPool.evidence_verified.is_(True),
        )
        if require_semantic:
            query = query.where(QuestionPool.semantic_verified.is_(True))
        if exclude:
            query = query.where(QuestionPool.fingerprint.notin_(tuple(exclude)))
        with self.session.begin():
            rows = list(self.session.scalars(query.order_by(func.rand()).limit(count)))
            now = utcnow()
            for row in rows:
                row.use_count = (row.use_count or 0) + 1
                row.last_used_at = now
            return [dict(row.payload) for row in rows]

    @staticmethod
    def _bound_generation(student_id: str):
        """任务在排队、运行或等待租约接管时，不能仅按卷龄回收它的空占位。"""
        return exists(
            select(1)
            .select_from(tasks.join(checkpoints, tasks.c.id == checkpoints.c.task_id))
            .where(
                tasks.c.student_id == student_id,
                tasks.c.operation == "generate",
                tasks.c.status.in_(("queued", "running")),
                checkpoints.c.step_key == PracticeTasks.RESERVATION_STEP,
                checkpoints.c.value["practice_id"].as_string().collate("utf8mb4_bin") == PracticeSession.id,
            )
        )

    def reserve(self, session: PracticeSession) -> None:
        """在学生行锁内计数并占用额度，提交后释放锁再调用模型。"""
        # 素材查询可能已经打开一致性读视图。先结束只读事务，再开始配额事务。
        self.session.rollback()
        now = utcnow()
        # 真实账号首次练习时本地同步缓存可能还没有学生行。补占位放在独立事务里，
        # 先提交再锁学生行，避免并发首练时与 SELECT ... FOR UPDATE 互相等待。
        with self.session.begin():
            if self.session.get(Student, session.student_id) is None:
                self.session.execute(
                    Student.__table__.insert()
                    .prefix_with("IGNORE")
                    .values(id=session.student_id, name="课程平台学员")
                )
        with self.session.begin():
            if self.guard is not None:
                self.guard(self.session)
            student = self.session.scalar(
                select(Student.id).where(Student.id == session.student_id).with_for_update()
            )
            if student is None:
                raise NotFoundException("学生不存在")
            # 异常退出可能留下没有题目的会话，只回收超时占位，保留已出题未交卷的记录。
            self.session.execute(
                delete(PracticeSession).where(
                    PracticeSession.student_id == session.student_id,
                    PracticeSession.session_type == session.session_type,
                    PracticeSession.status == "in_progress",
                    PracticeSession.question_count == 0,
                    PracticeSession.started_at < now - timedelta(minutes=30),
                    ~self._bound_generation(session.student_id),
                )
            )
            count = self._quota_count(session.student_id, session.session_type, now)
            limit = self._daily_limit(session.session_type)
            if count >= limit:
                raise DailyQuotaExceededException(
                    f"今日出题次数已达上限（已用 {count}/{limit} 次，含未交卷）"
                )
            session.started_at = now
            self.session.add(session)
            if self.on_reserve is not None:
                self.on_reserve(self.session, session.id)

    @staticmethod
    def _daily_limit(session_type: str) -> int:
        limit = DAILY_LIMITS[session_type]
        # 本地联调可通过被 Git 忽略的 .local-limits.json 临时调整，无需重启服务。
        path = Path(getenv("MBZ_LOCAL_LIMITS_FILE", ".local-limits.json"))
        if path.is_file():
            try:
                override = json.loads(path.read_text(encoding="utf-8")).get(session_type)
            except (OSError, ValueError):
                override = None
            if type(override) is int and override >= 0:
                return override
        # 兼容隔离库启动器使用的环境变量覆盖。
        if session_type == "practice":
            limit = int(getenv("MBZ_LOCAL_PRACTICE_DAILY_LIMIT", str(limit)))
        return limit

    def _quota_count(self, student_id: str, session_type: str, now: datetime) -> int:
        """统计当日已占用额度；超过 30 分钟且无在途任务的空占位视为可回收，不阻塞预检。"""
        count = self.session.scalar(
            select(func.count())
            .select_from(PracticeSession)
            .where(
                PracticeSession.student_id == student_id,
                PracticeSession.session_type == session_type,
                PracticeSession.started_at >= china_today_start_utc(now),
                PracticeSession.started_at < china_today_end_utc(now),
                or_(
                    PracticeSession.question_count > 0,
                    PracticeSession.started_at >= now - timedelta(minutes=30),
                    self._bound_generation(student_id),
                ),
            )
        )
        return int(count or 0)

    def check_quota(self, student_id: str, session_type: str) -> None:
        """在入队前做只读预检；正式占额仍由 reserve 在学生行锁内完成。"""
        self.session.rollback()
        now = utcnow()
        count = self._quota_count(student_id, session_type, now)
        limit = self._daily_limit(session_type)
        if count >= limit:
            raise DailyQuotaExceededException(f"今日出题次数已达上限（已用 {count}/{limit} 次，含未交卷）")

    def current(self, student_id: str, session_type: str) -> PracticeSession | None:
        """读取最近一份已出题、未交卷的试卷，供刷新后恢复。"""
        return self.session.scalar(
            select(PracticeSession)
            .where(
                PracticeSession.student_id == student_id,
                PracticeSession.session_type == session_type,
                PracticeSession.status == "in_progress",
                PracticeSession.question_count > 0,
            )
            .order_by(PracticeSession.started_at.desc(), PracticeSession.id.desc())
            .limit(1)
        )

    def write_questions(self, practice: PracticeSession, rows: list[PracticeQuestion]) -> None:
        """原子写入题目和最终题量。"""
        with self.session.begin():
            if self.guard is not None:
                self.guard(self.session)
            # 若占位已由后续请求回收，迟到的生成结果不能写入旧会话。
            current = self.session.scalar(
                select(PracticeSession)
                .where(PracticeSession.id == practice.id, PracticeSession.student_id == practice.student_id)
                .with_for_update()
            )
            if current is None:
                raise ConflictException("出题已超时，请重新发起")
            if current.question_count:
                raise ConflictException("试卷已生成")
            current.question_count = len(rows)
            self.session.add_all(rows)

    @staticmethod
    def new_session(**fields) -> PracticeSession:
        return PracticeSession(**fields)

    @staticmethod
    def new_question(**fields) -> PracticeQuestion:
        return PracticeQuestion(**fields)

    @contextmanager
    def submission(self, student_id: str, practice_id: str):
        """用连接级互斥锁防止跨进程重复批改。等待模型期间无行锁和未提交事务。"""
        key = sha256(f"grading:{student_id}:{practice_id}".encode()).hexdigest()
        with self.session.get_bind().connect() as connection:
            if connection.scalar(select(func.get_lock(key, 0))) != 1:
                raise ConflictException("试卷正在批改，请稍后查看结果")
            try:
                connection.commit()
                with Session(bind=connection, expire_on_commit=False) as session:
                    yield PracticeRepository(session, guard=self.guard)
            finally:
                # 连接池会复用物理连接，释放失败时必须丢弃连接。
                try:
                    connection.execute(select(func.release_lock(key)))
                except Exception:
                    connection.invalidate()
                    raise
        self.session.expire_all()

    def store_answers(self, rows: list[dict]) -> None:
        self.session.add_all(PracticeAnswer(**row) for row in rows)

    def release(self, practice_id: str) -> None:
        """生成未完成时撤销占额。题目和计数处在同一事务中。"""
        self.session.rollback()
        with self.session.begin():
            self.session.execute(
                delete(PracticeSession).where(
                    PracticeSession.id == practice_id,
                    PracticeSession.question_count == 0,
                    PracticeSession.status == "in_progress",
                )
            )

    def owned(self, practice_id: str, student_id: str, *, lock: bool = False) -> PracticeSession:
        if lock and self.guard is not None:
            self.guard(self.session)
        practice = self.reservation(practice_id, student_id, lock=lock)
        if practice is None or not practice.question_count:
            raise NotFoundException("练习记录不存在")
        return practice

    def reservation(self, practice_id: str, student_id: str, *, lock: bool = False) -> PracticeSession | None:
        """查询由当前学员持有的卷号，包括尚未填题的占位。"""
        query = select(PracticeSession).where(
            PracticeSession.id == practice_id,
            PracticeSession.student_id == student_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        return self.session.scalar(query)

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
