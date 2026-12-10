"""teaching_messages 表：助教会话消息（组员3 独占写入）。

D-17：营销与助教**分表存储**——表名即归属，各自只写自己的表，互不影响。
      因此本表**没有 `source` 列**（原 conversation_messages.source 的会话来源语义取消）。
D-07：时间列统一 created_at（原 create_time）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, LongText, utcnow


class TeachingMessage(Base):
    """助教会话消息。"""

    __tablename__ = "teaching_messages"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="msg_xxx")
    conversation_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True, comment="会话归组（前端生成，conv_ 前缀）"
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True, comment="学生（助教场景恒为 studentId）"
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="conversationRole 枚举")
    message: Mapped[str] = mapped_column(LongText, nullable=False, comment="消息正文")
    sources: Mapped[list | None] = mapped_column(
        JSON, nullable=True, comment="assistant 消息的溯源数组（课件位置 + 原文）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, comment="创建时间"
    )
