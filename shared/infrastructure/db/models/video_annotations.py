"""video_annotations 表：视频标注片段（同步缓存表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class VideoAnnotation(Base):
    """视频的起止句 / 兜底区间标注。"""

    __tablename__ = "video_annotations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    video_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属视频")
    start_sentence: Mapped[str | None] = mapped_column(Text, nullable=True, comment="起始句")
    end_sentence: Mapped[str | None] = mapped_column(Text, nullable=True, comment="结束句")
    fallback_range: Mapped[str | None] = mapped_column(Text, nullable=True, comment="兜底区间")
    note: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
