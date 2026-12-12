"""后台鉴权用例：登录 / 登出 / 当前身份。

口令只存哈希（admin_users.password_hash），校验通过才签发令牌；
令牌只存在进程内存里，重启即失效（本地演示口径，接口不变）。
"""

from __future__ import annotations

from contexts.admin_console.domain.constants import (
    ACTION_LOGIN,
    ACTION_LOGOUT,
    AUDIT_FAILED,
    AUDIT_SUCCESS,
)
from contexts.admin_console.domain.models import AdminIdentity
from contexts.admin_console.domain.ports import (
    AdminUserRepositoryPort,
    AuditRepositoryPort,
    PasswordHasherPort,
    TokenStorePort,
)
from shared.common.exception.base import UnauthorizedException
from shared.common.util.date_util import utcnow
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class AdminAuthService:
    """后台账号登录与身份解析。"""

    def __init__(
        self,
        *,
        users: AdminUserRepositoryPort,
        audits: AuditRepositoryPort,
        tokens: TokenStorePort,
        hasher: PasswordHasherPort,
        token_ttl_seconds: int = 8 * 60 * 60,
    ) -> None:
        self._users = users
        self._audits = audits
        self._tokens = tokens
        self._hasher = hasher
        self._ttl = token_ttl_seconds

    def login(self, *, username: str, password: str) -> dict:
        """账号密码登录，返回令牌、有效期与身份信息。"""
        account = (username or "").strip()
        if not account or not password:
            raise UnauthorizedException("请输入账号和密码")
        row = self._users.get_by_username(account)
        if row is None or not row.get("is_active"):
            # 账号不存在时没有可归属的 admin_id（审计表 admin_id 非空），
            # 只留日志，不写审计行，避免审计表挂上不存在的操作人。
            logger.warning("event=admin_login_unknown_account", username=account[:64])
            raise UnauthorizedException("账号或密码不正确")
        if not self._hasher.verify(password, str(row.get("password_hash") or "")):
            self._audit(
                str(row["id"]),
                ACTION_LOGIN,
                "user",
                str(row["id"]),
                {"username": account, "reason": "password_mismatch"},
                result=AUDIT_FAILED,
            )
            raise UnauthorizedException("账号或密码不正确")

        admin_id = str(row["id"])
        token, expires_at = self._tokens.issue(admin_id, ttl_seconds=self._ttl)
        self._users.touch_login(admin_id, utcnow())
        self._audit(admin_id, ACTION_LOGIN, "user", admin_id, {"username": account})
        identity = self._identity_of(row)
        return {
            "token": token,
            "expiresAt": expires_at,
            "profile": {
                "adminId": identity.admin_id,
                "username": identity.username,
                "displayName": identity.display_name,
                "permissions": list(identity.permissions),
            },
        }

    def logout(self, token: str) -> None:
        """撤销令牌。"""
        admin_id = self._tokens.resolve(token)
        self._tokens.revoke(token)
        if admin_id:
            self._audit(admin_id, ACTION_LOGOUT, "user", admin_id, None)

    def identity(self, token: str) -> AdminIdentity:
        """按令牌解析当前身份；无效或过期抛 401。"""
        if not token:
            raise UnauthorizedException("请先登录")
        admin_id = self._tokens.resolve(token)
        if not admin_id:
            raise UnauthorizedException("登录已失效，请重新登录")
        row = self._users.get(admin_id)
        if row is None or not row.get("is_active"):
            raise UnauthorizedException("账号已停用，请联系管理员")
        return self._identity_of(row)

    @staticmethod
    def _identity_of(row: dict) -> AdminIdentity:
        permissions = row.get("permissions") or []
        if isinstance(permissions, str):
            permissions = [permissions]
        return AdminIdentity(
            admin_id=str(row["id"]),
            username=str(row.get("username") or ""),
            display_name=str(row.get("display_name") or ""),
            permissions=tuple(str(item) for item in permissions),
        )

    def _audit(
        self,
        admin_id: str,
        action: str,
        target_type: str,
        target_id: str | None,
        detail: dict | None,
        result: str = AUDIT_SUCCESS,
    ) -> None:
        try:
            self._audits.write(
                admin_id=admin_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                result=result,
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计写失败不能影响主流程，但要留痕
            logger.error(
                "event=admin_audit_write_failed",
                action=action,
                error_type=type(exc).__name__,
            )
