"""MySQL 任务队列和卷号占位。业务写入与任务租约使用同一数据库。"""

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import and_, delete, insert, or_, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from contexts.self_practice.domain.ports import TaskLeaseLost
from contexts.self_practice.infrastructure.task_schema import checkpoints, tasks
from shared.common.exception.base import ConflictException, NotFoundException
from shared.common.util.date_util import utcnow
from shared.infrastructure.db.models.students import Student


def digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


class PracticeTasks:
    RESERVATION_STEP = "practice_reservation"

    def bind_reservation(self, session: Session, task: dict, practice_id: str) -> None:
        """占位及任务归属在同一事务提交；卷号冲突会一起回滚。"""
        key = (checkpoints.c.task_id == task["id"], checkpoints.c.step_key == self.RESERVATION_STEP)
        existing = session.scalar(select(checkpoints.c.value).where(*key))
        if existing is None:
            session.execute(
                insert(checkpoints).values(
                    task_id=task["id"], step_key=self.RESERVATION_STEP, value={"practice_id": practice_id}
                )
            )
        elif existing["practice_id"] != practice_id:
            raise ConflictException("出题任务已绑定其他卷号")

    @staticmethod
    def _active_generation(session: Session, student_id: str, mode: str):
        return (
            session.execute(
                select(tasks)
                .where(
                    tasks.c.student_id == student_id,
                    tasks.c.operation == "generate",
                    tasks.c.status.in_(("queued", "running")),
                    tasks.c.payload["mode"].as_string() == mode,
                )
                .order_by(tasks.c.created_at, tasks.c.id)
                .limit(1)
            )
            .mappings()
            .first()
        )

    def current_generation(self, student_id: str, mode: str) -> dict | None:
        with self.factory() as session:
            row = self._active_generation(session, student_id, mode)
            return dict(row) if row else None

    def __init__(self, factory, *, lease_seconds: int = 120):
        self.factory = factory
        self.lease_duration = timedelta(seconds=lease_seconds)

    def read(self, task_id: str, student_id: str) -> dict:
        with self.factory() as session:
            row = (
                session.execute(
                    select(
                        tasks.c.id,
                        tasks.c.operation,
                        tasks.c.status,
                        tasks.c.request_digest,
                        tasks.c.result,
                        tasks.c.error,
                    ).where(tasks.c.id == task_id, tasks.c.student_id == student_id)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise NotFoundException("练习任务不存在")
        return dict(row)

    def enqueue(
        self, task_id: str, student_id: str, operation: str, request_data: dict, payload: dict
    ) -> dict:
        request_digest = digest(request_data)
        try:
            with self.factory.begin() as session:
                if operation == "generate":
                    # 首次发卷补学生占位。重复键时直接取得排他锁并保留原姓名，
                    # 避免并发 INSERT IGNORE 取得共享锁后同时执行 FOR UPDATE 引发死锁。
                    session.execute(
                        mysql_insert(Student)
                        .values(id=student_id, name="课程平台学员")
                        .on_duplicate_key_update(id=Student.id)
                    )
                    # 同学员的发起操作串行检查，跨标签页的不同任务键也复用在途任务。
                    student = session.scalar(
                        select(Student.id).where(Student.id == student_id).with_for_update()
                    )
                    if student is None:
                        raise NotFoundException("学生不存在")
                    existing = session.execute(select(tasks).where(tasks.c.id == task_id)).mappings().first()
                    if existing is not None:
                        if existing["student_id"] != student_id:
                            raise NotFoundException("练习任务不存在")
                        if existing["request_digest"] != request_digest or existing["operation"] != operation:
                            raise ConflictException("该任务标识已用于另一份请求")
                        return dict(existing)
                    active = self._active_generation(session, student_id, payload["mode"])
                    if active is not None:
                        if active["payload"]["course_id"] != payload["course_id"]:
                            raise ConflictException("已有其他课程的试卷正在生成")
                        if payload["mode"] == "chapter_exam" and (
                            active["payload"]["chapter_id"] != payload["chapter_id"]
                        ):
                            raise ConflictException("其他章节的考试正在生成，请先完成该考试")
                        return dict(active)
                session.execute(
                    insert(tasks).values(
                        id=task_id,
                        student_id=student_id,
                        operation=operation,
                        status="queued",
                        payload=payload,
                        request_digest=request_digest,
                        created_at=utcnow(),
                        claims=0,
                    )
                )
        except IntegrityError:
            # 客户端可用同一键重送。键被其他账号或不同输入使用时，不透露旧任务内容。
            row = self.read(task_id, student_id)
            if row["operation"] != operation or row["request_digest"] != request_digest:
                raise ConflictException("该任务标识已用于另一份请求") from None
            return row
        return self.read(task_id, student_id)

    def claim(self) -> dict | None:
        now = utcnow()
        with self.factory.begin() as session:
            row = (
                session.execute(
                    select(tasks)
                    .where(
                        or_(
                            tasks.c.status == "queued",
                            and_(tasks.c.status == "running", tasks.c.lease_until <= now),
                        )
                    )
                    .order_by(tasks.c.created_at, tasks.c.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            values = dict(
                status="running",
                lease_token=uuid4().hex,
                lease_until=now + self.lease_duration,
                claims=row["claims"] + 1,
            )
            session.execute(update(tasks).where(tasks.c.id == row["id"]).values(**values))
            return dict(row) | values

    def guard(self, session: Session, task: dict) -> None:
        """持任务行锁执行写入，过期工作进程不得覆盖新进程的结果。"""
        token = session.scalar(
            select(tasks.c.lease_token)
            .where(
                tasks.c.id == task["id"],
                tasks.c.status == "running",
                tasks.c.lease_until > utcnow(),
            )
            .with_for_update()
        )
        if token != task["lease_token"]:
            raise TaskLeaseLost()

    @contextmanager
    def leased_session(self, task: dict) -> Iterator[Session]:
        """只在读写工作流状态时短暂锁定任务，接管后拒绝旧进程写入。"""
        with self.factory.begin() as session:
            self.guard(session, task)
            session.execute(
                update(tasks)
                .where(tasks.c.id == task["id"])
                .values(lease_until=utcnow() + self.lease_duration)
            )
            yield session

    def reservation(self, task: dict) -> dict | None:
        with self.leased_session(task) as session:
            return session.scalar(
                select(checkpoints.c.value).where(
                    checkpoints.c.task_id == task["id"], checkpoints.c.step_key == self.RESERVATION_STEP
                )
            )

    def finish(self, task: dict, *, result: dict | None = None, error: dict | None = None) -> None:
        with self.factory.begin() as session:
            self.guard(session, task)
            if error and task["operation"] == "generate":
                from shared.infrastructure.db.models.practice_sessions import PracticeSession

                binding = session.scalar(
                    select(checkpoints.c.value).where(
                        checkpoints.c.task_id == task["id"], checkpoints.c.step_key == self.RESERVATION_STEP
                    )
                )
                if binding:
                    session.execute(
                        delete(PracticeSession).where(
                            PracticeSession.id == binding["practice_id"],
                            PracticeSession.student_id == task["student_id"],
                            PracticeSession.status == "in_progress",
                            PracticeSession.question_count == 0,
                        )
                    )
            session.execute(
                update(tasks)
                .where(tasks.c.id == task["id"])
                .values(
                    status="failed" if error is not None else "succeeded",
                    result=result,
                    error=error,
                    payload={},
                    lease_token=None,
                    lease_until=None,
                )
            )
            session.execute(delete(checkpoints).where(checkpoints.c.task_id == task["id"]))

    @staticmethod
    def practice_id(task: dict) -> str:
        # 前 12 位十六进制满足冻结的 pr_ ID 形状；完整熵仍保留在任务行中。
        return "pr_" + task["id"].replace("-", "")[:12]
