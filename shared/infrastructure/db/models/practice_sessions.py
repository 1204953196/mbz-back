"""practice_sessions 表：练习/考试会话（业务表，组员1 负责实现）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, DateTime, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class PracticeSession(Base):
    """练习 / 章节考试会话；totalScore 按 D-03 归一到百分制，fullScore 恒为 100。"""

    __tablename__ = "practice_sessions"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="pr_xxx")
    student_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="学生")
    course_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="归属课程")
    course_title: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="课程标题")
    chapter_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
        comment="章节（章节考试用）",
    )
    session_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="practice",
        server_default="practice",
        comment="sessionType 枚举",
    )
    video_ids: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="本次选中视频列表")
    question_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="题目总数",
    )
    correct_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="答对数",
    )
    total_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True, comment="百分制总分")
    full_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        default=Decimal("100"),
        server_default="100",
        comment="恒为 100",
    )
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="开始时间")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="提交时间")
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="in_progress",
        server_default="in_progress",
        comment="practiceStatus 枚举",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        comment="更新时间",
    )
