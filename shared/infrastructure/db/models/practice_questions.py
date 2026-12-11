"""practice_questions 表：题目（业务表，组员1 负责实现）。

content / reference_answer 为 JSON，结构见 02 文档 §6.3。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class PracticeQuestion(Base):
    """练习题目。"""

    __tablename__ = "practice_questions"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="q_xxx")
    practice_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属练习")
    video_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="来源视频")
    question_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="multi_choice/short_answer/code_fill/scenario",
    )
    content: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="题干/选项/代码/场景")
    reference_answer: Mapped[dict | None] = mapped_column(JSON, nullable=True, comment="参考答案")
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True, comment="解析")
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        server_default="active",
        comment="questionStatus 枚举",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
