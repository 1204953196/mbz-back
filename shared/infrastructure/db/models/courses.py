"""courses 表：课程（同步缓存表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class Course(Base):
    """课程，含一级/二级分类。"""

    __tablename__ = "courses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="cou_xxx")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="课程名")
    subject_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="一级分类")
    subject_name: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="一级分类名")
    sub_subject_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="二级分类")
    sub_subject_name: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="二级分类名")
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="时长（分钟）")
    cover_url: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="封面")
    intro: Mapped[str | None] = mapped_column(Text, nullable=True, comment="简介")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
