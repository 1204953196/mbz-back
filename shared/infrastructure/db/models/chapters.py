"""chapters 表：章节（由既有课程系统同步而来，只读，组长维护）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, LongText, utcnow


class Chapter(Base):
    """章节，逻辑关联 documents / courses。"""

    __tablename__ = "chapters"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(32), primary_key=True, comment="外部透传：上游 chapterId")
    course_id: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        index=True,
        comment="所属课程（外部透传，学情按课程聚合用）",
    )
    document_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属文档")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="章节标题")
    content_md: Mapped[str | None] = mapped_column(
        LongText,
        nullable=True,
        comment="整章 Markdown（保留标题与代码块）",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="顺序",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
