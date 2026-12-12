"""后台鉴权用例单测。"""

from __future__ import annotations

import pytest

from contexts.admin_console.application.auth_service import AdminAuthService
from shared.common.exception.base import UnauthorizedException


def _service(fakes, users=None):
    if users is None:
        users = [
            {
                "id": "adm_000000000001",
                "username": "admin",
                "password_hash": fakes["hasher"].hash("secret"),
                "display_name": "管理员",
                "permissions": ["kb.sales", "kb.teaching"],
                "is_active": True,
            }
        ]
        fakes["users"].rows = {user["id"]: dict(user) for user in users}
    return AdminAuthService(
        users=fakes["users"],
        audits=fakes["audits"],
        tokens=fakes["tokens"],
        hasher=fakes["hasher"],
        token_ttl_seconds=3600,
    )


def test_login_returns_token_and_profile(fakes):
    service = _service(fakes)
    result = service.login(username="admin", password="secret")
    assert result["token"]
    assert result["profile"]["username"] == "admin"
    assert result["profile"]["permissions"] == ["kb.sales", "kb.teaching"]
    assert any(entry["action"] == "auth.login" for entry in fakes["audits"].entries)


def test_login_with_wrong_password_is_rejected(fakes):
    service = _service(fakes)
    with pytest.raises(UnauthorizedException):
        service.login(username="admin", password="wrong")


def test_login_of_inactive_account_is_rejected(fakes):
    service = _service(fakes)
    fakes["users"].rows["adm_000000000001"]["is_active"] = False
    with pytest.raises(UnauthorizedException):
        service.login(username="admin", password="secret")


def test_identity_requires_valid_token(fakes):
    service = _service(fakes)
    with pytest.raises(UnauthorizedException):
        service.identity("")
    with pytest.raises(UnauthorizedException):
        service.identity("unknown-token")


def test_logout_revokes_token(fakes):
    service = _service(fakes)
    token = service.login(username="admin", password="secret")["token"]
    assert service.identity(token).username == "admin"
    service.logout(token)
    with pytest.raises(UnauthorizedException):
        service.identity(token)
