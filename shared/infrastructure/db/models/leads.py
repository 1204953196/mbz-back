"""leads 表：销售线索（业务表，组员2 负责实现，DDL 由组长维护）。

channel 字段命名遵循 D-09：线索渠道叫 lead.channel，不与 conversation_message.source 混淆。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import Base, utcnow


class Lead(Base):
    """销售线索。"""

    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="lead_xxx")
    student_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="学生（游客为空）")
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True, comment="关联会话")
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="联系电话")
    wechat: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="微信")
    intent_subject: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="意向方向")
    intent_position: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="意向岗位")
    channel: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="leadChannel 枚举")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="new", server_default="new", comment="leadStatus 枚举")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    vip_reported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="0", comment="是否已挂接 VIP 报到")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow, comment="更新时间")
