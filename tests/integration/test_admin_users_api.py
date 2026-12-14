"""后台账号管理接口冒烟（假端口，不依赖 MySQL）。

覆盖统一响应、users 权限判定，以及内置 admin 账号在 HTTP 层的删除保护。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app
from contexts.admin_console.application.user_service import AdminUserService
from contexts.admin_console.domain.models import AdminIdentity
from contexts.admin_console.interface import routes as admin_routes
from contexts.admin_console.interface.dependencies import current_admin
from contexts.admin_console.tests.conftest import (
    FakeAuditRepository,
    FakePasswordHasher,
    FakeUserRepository,
)

ADMIN_ID = "adm_000000000001"
PREFIX = "/api/v1/admin/users"


@pytest.fixture
def api(monkeypatch):
    hasher = FakePasswordHasher()
    users = FakeUserRepository(
        [
            {
                "id": ADMIN_ID,
                "username": "admin",
                "password_hash": hasher.hash("secret"),
                "display_name": "管理员",
                "permissions": ["users"],
                "is_active": True,
            }
        ]
    )
    service = AdminUserService(
        users=users, audits=FakeAuditRepository(), hasher=hasher
    )
    monkeypatch.setattr(admin_routes, "get_user_service", lambda: service)
    app.dependency_overrides[current_admin] = lambda: AdminIdentity(
        admin_id=ADMIN_ID,
        username="admin",
        display_name="管理员",
        permissions=("users",),
    )
    yield TestClient(app), users
    app.dependency_overrides.clear()


def test_list_returns_unified_envelope_without_password(api):
    client, _ = api
    resp = client.get(PREFIX)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0 and body["message"] == "ok" and body["traceId"]
    assert set(body["data"]) == {"items", "total", "page", "pageSize"}
    first = body["data"]["items"][0]
    assert first["username"] == "admin"
    assert "passwordHash" not in first and "password_hash" not in first


def test_builtin_admin_cannot_be_deleted_over_http(api):
    client, users = api
    resp = client.delete(f"{PREFIX}/{ADMIN_ID}")
    assert resp.status_code == 409
    assert "admin 不可删除" in resp.json()["message"]
    assert users.get(ADMIN_ID) is not None


def test_create_update_and_delete_flow(api):
    client, users = api
    created = client.post(
        PREFIX,
        json={
            "username": "teacher01",
            "password": "secret123",
            "displayName": "王老师",
            "permissions": ["kb.teaching"],
        },
    )
    assert created.status_code == 200, created.text
    admin_id = created.json()["data"]["adminId"]
    assert admin_id.startswith("adm_")
    assert users.get(admin_id) is not None

    updated = client.patch(
        f"{PREFIX}/{admin_id}", json={"displayName": "李老师", "isActive": False}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["displayName"] == "李老师"
    assert updated.json()["data"]["isActive"] is False

    deleted = client.delete(f"{PREFIX}/{admin_id}")
    assert deleted.status_code == 200
    assert deleted.json()["data"] is None
    assert users.get(admin_id) is None


def test_missing_permission_is_forbidden(api):
    client, _ = api
    app.dependency_overrides[current_admin] = lambda: AdminIdentity(
        admin_id=ADMIN_ID,
        username="admin",
        display_name="管理员",
        permissions=("kb.sales",),
    )
    resp = client.get(PREFIX)
    assert resp.status_code == 403
