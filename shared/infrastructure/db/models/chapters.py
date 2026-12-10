"""chapters 表：章节（同步缓存表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class Chapter(Base):
    """章节，逻辑关联 documents。"""

    __tablename__ = "chapters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="cha_xxx")
    document_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属文档")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="章节标题")
    content_md: Mapped[str | None] = mapped_column(Text, nullable=True, comment="整章 Markdown")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="顺序")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
