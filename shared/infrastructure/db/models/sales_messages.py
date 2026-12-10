"""sales_messages 表：营销客服会话消息（组员2 独占写入）。

D-17：营销与助教**分表存储**——表名即归属，各自只写自己的表，互不影响。
      因此本表**没有 `source` 列**（原 conversation_messages.source 的会话来源语义取消）。
D-07：时间列统一 created_at（原 create_time）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, String
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, LongText, utcnow


class SalesMessage(Base):
    """营销客服会话消息。"""

    __tablename__ = "sales_messages"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="msg_xxx")
    conversation_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True, comment="会话归组（前端生成，conv_ 前缀）"
    )
    user_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, index=True, comment="用户（游客咨询为空）"
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False, comment="conversationRole 枚举")
    message: Mapped[str] = mapped_column(LongText, nullable=False, comment="消息正文")
    sources: Mapped[list | None] = mapped_column(
        JSON, nullable=True, comment="assistant 消息的溯源数组（FAQ 来源）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), nullable=False, default=utcnow, comment="创建时间"
    )
