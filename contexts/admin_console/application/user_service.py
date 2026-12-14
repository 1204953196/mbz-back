"""后台账号管理用例：账号的增删改查、权限配置与内置账号保护。

口令只经 PasswordHasherPort 生成哈希后落库，接口层拿到的字典永不含明文口令；
内置管理员账号（DEFAULT_ADMIN_USERNAME）不可删除、不可停用，避免把自己锁在后台外面。
"""

from __future__ import annotations

import re
from typing import Any

from contexts.admin_console.domain.constants import (
    ACTION_USER_CREATE,
    ACTION_USER_DELETE,
    ACTION_USER_DISABLE,
    ACTION_USER_UPDATE,
    ADMIN_PERMISSIONS,
    DEFAULT_ADMIN_USERNAME,
)
from contexts.admin_console.domain.ports import (
    AdminUserRepositoryPort,
    AuditRepositoryPort,
    PasswordHasherPort,
)
from shared.common.exception.base import (
    BusinessRuleViolationException,
    ConflictException,
    NotFoundException,
)
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import new_admin_id
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

_USERNAME_RE = re.compile(r"^[^\s]{2,64}$")


def normalize_username(value: object) -> str:
    """登录名：去首尾空白，2~64 个非空白字符。"""
    text = str(value or "").strip()
    if not _USERNAME_RE.fullmatch(text):
        raise BusinessRuleViolationException("登录名需为 2~64 个字符，且不能包含空白")
    return text


def normalize_password(value: object) -> str:
    """口令：6~128 个字符（与默认种子口令长度一致）。"""
    text = str(value or "")
    if len(text) < 6 or len(text) > 128:
        raise BusinessRuleViolationException("密码长度需在 6~128 个字符之间")
    return text


def normalize_display_name(value: object) -> str:
    """展示名：1~64 个字符。"""
    text = str(value or "").strip()
    if not text or len(text) > 64:
        raise BusinessRuleViolationException("展示名需为 1~64 个字符")
    return text


def normalize_permissions(value: object) -> list[str]:
    """权限键白名单校验；去重且保持顺序，未知键一律拒绝。"""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise BusinessRuleViolationException("权限列表格式不正确")
    result: list[str] = []
    for item in value:
        key = str(item).strip()
        if key not in ADMIN_PERMISSIONS:
            raise BusinessRuleViolationException(f"未知权限键：{key}")
        if key not in result:
            result.append(key)
    return result


class AdminUserService:
    """后台账号用例（不碰 HTTP、不写 SQL，端口全部注入）。"""

    def __init__(
        self,
        *,
        users: AdminUserRepositoryPort,
        audits: AuditRepositoryPort,
        hasher: PasswordHasherPort,
    ) -> None:
        self._users = users
        self._audits = audits
        self._hasher = hasher

    def list_users(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """账号分页，关键字匹配登录名或展示名。"""
        return self._users.list(keyword=keyword, page=page, page_size=page_size)

    def create_user(
        self,
        *,
        actor_admin_id: str,
        username: str,
        password: str,
        display_name: str,
        permissions: list[str] | None = None,
    ) -> dict[str, Any]:
        """创建账号：口令哈希后落库，写审计。"""
        login_name = normalize_username(username)
        secret = normalize_password(password)
        name = normalize_display_name(display_name)
        keys = normalize_permissions(permissions)
        if self._users.get_by_username(login_name) is not None:
            raise ConflictException("登录名已存在，请换一个")
        now = utcnow()
        row = self._users.add(
            {
                "id": new_admin_id(),
                "username": login_name,
                "password_hash": self._hasher.hash(secret),
                "display_name": name,
                "permissions": keys,
                "is_active": True,
                "created_at": now,
                "updated_at": now,
            }
        )
        self._audit(
            actor_admin_id,
            ACTION_USER_CREATE,
            str(row["id"]),
            {"username": login_name},
        )
        return row

    def update_user(
        self,
        *,
        actor_admin_id: str,
        admin_id: str,
        display_name: str | None = None,
        permissions: list[str] | None = None,
        is_active: bool | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        """修改账号：字段缺省表示不改；口令传空串同样视为不改。"""
        row = self._users.get(admin_id)
        if row is None:
            raise NotFoundException("账号不存在")
        fields: dict[str, Any] = {}
        if display_name is not None:
            fields["display_name"] = normalize_display_name(display_name)
        if permissions is not None:
            fields["permissions"] = normalize_permissions(permissions)
        if is_active is not None:
            active = bool(is_active)
            if not active and str(row.get("username")) == DEFAULT_ADMIN_USERNAME:
                raise BusinessRuleViolationException("内置管理员账号 admin 不能停用")
            fields["is_active"] = active
        if password:
            fields["password_hash"] = self._hasher.hash(normalize_password(password))

        if not fields:
            return row
        updated = self._users.update(admin_id, **fields)
        action = (
            ACTION_USER_DISABLE
            if fields.get("is_active") is False
            else ACTION_USER_UPDATE
        )
        self._audit(
            actor_admin_id,
            action,
            admin_id,
            {"username": row.get("username"), "fields": sorted(fields)},
        )
        return updated

    def delete_user(self, *, actor_admin_id: str, admin_id: str) -> None:
        """删除账号；内置 admin 与当前登录账号都不可删除。"""
        row = self._users.get(admin_id)
        if row is None:
            raise NotFoundException("账号不存在")
        if str(row.get("username")) == DEFAULT_ADMIN_USERNAME:
            raise ConflictException("内置管理员账号 admin 不可删除")
        if admin_id == actor_admin_id:
            raise ConflictException("不能删除当前登录的账号")
        self._users.delete(admin_id)
        self._audit(
            actor_admin_id,
            ACTION_USER_DELETE,
            admin_id,
            {"username": row.get("username")},
        )

    def _audit(
        self,
        admin_id: str,
        action: str,
        target_id: str,
        detail: dict[str, Any] | None,
    ) -> None:
        try:
            self._audits.write(
                admin_id=admin_id,
                action=action,
                target_type="user",
                target_id=target_id,
                result="success",
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计写失败不能影响主流程，但要留痕
            logger.error(
                "event=admin_audit_write_failed",
                action=action,
                error_type=type(exc).__name__,
            )
