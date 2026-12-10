"""documents 表：课件文档（同步缓存表）。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class Document(Base):
    """课件文档。"""

    __tablename__ = "documents"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="doc_xxx")
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="文档标题")
    source_path: Mapped[str] = mapped_column(String(512), nullable=False, comment="data/docs/xxx.md")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
