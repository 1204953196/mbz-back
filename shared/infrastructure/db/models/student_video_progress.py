"""student_video_progress 表：学生视频学习进度（同步缓存表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class StudentVideoProgress(Base):
    """学习进度；completed_at 非空表示已学完。"""

    __tablename__ = "student_video_progress"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    student_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="学生")
    video_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="视频")
    chapter_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="章节")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="学完时间")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
