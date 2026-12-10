"""practice_answers 表：作答记录（业务表，组员1 负责实现）。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, DateTime, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class PracticeAnswer(Base):
    """学生作答与批改结果（单题得分 0 / 0.5 / 1）。"""

    __tablename__ = "practice_answers"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="ans_xxx")
    practice_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属练习")
    question_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="题目")
    student_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="学生")
    answer_content: Mapped[object | None] = mapped_column(JSON, nullable=True, comment="学生作答")
    is_correct: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        comment="是否正确",
    )
    score: Mapped[Decimal] = mapped_column(
        Numeric(4, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="单题得分",
    )
    feedback: Mapped[str | None] = mapped_column(Text, nullable=True, comment="批改反馈")
    answered_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        comment="作答时间",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
