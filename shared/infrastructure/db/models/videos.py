"""videos 表：视频（同步缓存表）。

content_md 是出题上下文（FR-012），summary 是章节考试出题上下文（FR-036）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class Video(Base):
    """视频，逻辑关联 chapters。"""

    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="vid_xxx")
    chapter_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="所属章节")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="视频标题")
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="时长（秒）")
    mp4_url: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="视频地址")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0", comment="讲解顺序")
    content_md: Mapped[str | None] = mapped_column(Text, nullable=True, comment="视频讲解内容")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True, comment="知识点摘要")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
