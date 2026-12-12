"""后台账号与操作审计两张表（D-18 / 02 文档 §4.3）。

admin_users：后台管理员账号，口令只存哈希（永不出接口）。
admin_audit_logs：上传 / 审核 / 编辑 / 删除 / 回滚 / 配置修改等高影响操作的留痕；
                  detail 只记元信息，不含资料正文、不含密钥。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, utcnow


class AdminUser(Base):
    """后台管理员账号。"""

    __tablename__ = "admin_users"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="adm_xxx")
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, comment="登录名")
    password_hash: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="口令哈希（永不出接口）"
    )
    display_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="展示名")
    permissions: Mapped[list] = mapped_column(
        JSON, nullable=False, comment="adminPermission 键数组"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1", comment="停用后不可登录"
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="最近登录时间（存 UTC）"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow, comment="更新时间"
    )


class AdminAuditLog(Base):
    """后台操作审计。"""

    __tablename__ = "admin_audit_logs"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="aud_xxx")
    admin_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True, comment="操作人（adm_xxx）"
    )
    action: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True, comment="动作键，如 document.upload / index.activate"
    )
    target_type: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="document / chunk / index / setting / user"
    )
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True, comment="操作对象 ID")
    result: Mapped[str] = mapped_column(String(16), nullable=False, comment="auditResult 枚举")
    detail: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, comment="元信息（不含资料正文、不含密钥）"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, index=True, comment="创建时间"
    )
