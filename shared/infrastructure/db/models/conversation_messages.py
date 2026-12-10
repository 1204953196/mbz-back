"""conversation_messages 表：会话消息（组员2、组员3 各写自己的 source）。

D-07：时间列统一 created_at（原 create_time）。
D-09：source 仅表示会话来源（sales/teaching），不是线索渠道。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class ConversationMessage(Base):
    """客服 / 助教会话消息。"""

    __tablename__ = "conversation_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="msg_xxx")
    conversation_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True, comment="会话归组（前端生成）")
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="游客为空；助教存 studentId")
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="conversationRole 枚举")
    message: Mapped[str] = mapped_column(Text, nullable=False, comment="消息正文")
    source: Mapped[str] = mapped_column(String(16), nullable=False, index=True, comment="conversationSource 枚举 sales/teaching")
    sources: Mapped[list | None] = mapped_column(JSON, nullable=True, comment="assistant 消息的溯源数组")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
