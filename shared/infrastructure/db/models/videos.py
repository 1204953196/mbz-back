"""videos 表：视频（由既有课程系统同步而来，只读，组长维护）。

依据 D-14 / D-15 / D-16：
- id 是**数字型雪花 ID**（示例 2038618714734256130），必须按字符串存取与下发（JS 精度红线）
- duration_seconds 是**浮点秒**（Numeric(10,3)），分钟由 durationSeconds/60 换算，不取整
- course_document 是出题上下文（FR-012），summary 是章节考试出题上下文（FR-036）
- 不存视频文件地址、不做锚点截取（video_annotations 表已废弃）
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, LongText, utcnow


class Video(Base):
    """视频，逻辑关联 chapters / courses。"""

    __tablename__ = "videos"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(
        String(32),
        primary_key=True,
        comment="外部透传：上游 id（雪花 ID 字符串）",
    )
    course_id: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        index=True,
        comment="所属课程（外部透传）",
    )
    chapter_id: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        index=True,
        comment="所属章节（外部透传）",
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="视频标题")
    video_source_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="上游视频源标识（透传，不使用）",
    )
    video_original_name: Mapped[str | None] = mapped_column(
        String(512),
        nullable=True,
        comment="原始文件名（透传）",
    )
    sort_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="讲解顺序（上游 sort）",
    )
    duration_seconds: Mapped[Decimal] = mapped_column(
        Numeric(10, 3),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="时长（浮点秒，D-15）",
    )
    course_document: Mapped[str | None] = mapped_column(
        LongText,
        nullable=True,
        comment="课件内容（出题上下文 FR-012）",
    )
    summary: Mapped[str | None] = mapped_column(
        LongText,
        nullable=True,
        comment="知识点摘要（章节考试上下文 FR-036）",
    )
    status: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        comment="上游状态（透传，不参与业务判断）",
    )
    progress: Mapped[Decimal | None] = mapped_column(
        Numeric(5, 3),
        nullable=True,
        comment="上游观看进度（参考值）",
    )
    is_free: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        comment="是否免费",
    )
    play_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="播放次数（透传）",
    )
    size: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="文件大小（透传）")
    version: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="版本号（透传）")
    doc_title: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="关联文档标题（透传）")
    doc_url: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="关联文档地址（透传）")
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        comment="上游创建时间（存 UTC）",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        comment="上游修改时间",
    )
