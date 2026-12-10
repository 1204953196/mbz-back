"""courses 表：课程（由既有课程系统同步而来，只读，组长维护）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class Course(Base):
    """课程，含一级/二级分类；id 为外部透传。"""

    __tablename__ = "courses"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="外部透传：上游 courseId")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="课程名")
    subject_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="一级分类")
    subject_name: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="一级分类名")
    sub_subject_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
        comment="二级分类",
    )
    sub_subject_name: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="二级分类名")
    duration_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="时长（分钟）",
    )
    cover_url: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="封面")
    intro: Mapped[str | None] = mapped_column(Text, nullable=True, comment="简介")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
