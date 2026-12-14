"""后台账号管理用例单测（假端口，不碰 DB / 网络）。"""

from __future__ import annotations

import pytest

from contexts.admin_console.application.user_service import (
    AdminUserService,
    normalize_permissions,
    normalize_username,
)
from shared.common.exception.base import (
    BusinessRuleViolationException,
    ConflictException,
    NotFoundException,
)

ADMIN_ID = "adm_000000000001"


def _seed_admin(fakes) -> None:
    fakes["users"].rows[ADMIN_ID] = {
        "id": ADMIN_ID,
        "username": "admin",
        "password_hash": fakes["hasher"].hash("secret"),
        "display_name": "管理员",
        "permissions": ["kb.sales", "users"],
        "is_active": True,
    }


def _service(fakes) -> AdminUserService:
    _seed_admin(fakes)
    return AdminUserService(
        users=fakes["users"],
        audits=fakes["audits"],
        hasher=fakes["hasher"],
    )


def _create(service, **overrides):
    payload = {
        "actor_admin_id": ADMIN_ID,
        "username": "teacher01",
        "password": "secret123",
        "display_name": "王老师",
        "permissions": ["kb.teaching"],
    }
    payload.update(overrides)
    return service.create_user(**payload)


def test_create_user_hashes_password_and_writes_audit(fakes):
    service = _service(fakes)
    created = _create(service)

    assert created["id"].startswith("adm_")
    assert "password" not in created
    assert created["password_hash"] != "secret123"
    assert fakes["hasher"].verify("secret123", created["password_hash"])
    assert created["permissions"] == ["kb.teaching"]
    assert created["is_active"] is True
    assert any(
        entry["action"] == "user.create" and entry["target_type"] == "user"
        for entry in fakes["audits"].entries
    )


def test_create_duplicate_username_is_rejected(fakes):
    service = _service(fakes)
    _create(service)
    with pytest.raises(ConflictException, match="登录名已存在"):
        _create(service)


def test_create_rejects_unknown_permission(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException, match="未知权限键"):
        _create(service, permissions=["not.a.permission"])


def test_short_password_is_rejected(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException, match="密码长度"):
        _create(service, password="123")


def test_username_must_not_contain_whitespace(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException, match="登录名"):
        _create(service, username="bad name")


def test_normalize_permissions_dedupes_and_keeps_order():
    assert normalize_permissions(["users", "kb.sales", "users"]) == [
        "users",
        "kb.sales",
    ]
    assert normalize_username("  admin  ") == "admin"


def test_list_users_filters_and_paginates(fakes):
    service = _service(fakes)
    _create(service, username="teacher01", display_name="王老师")
    _create(service, username="teacher02", display_name="李老师")

    items, total = service.list_users(keyword="teacher", page=1, page_size=1)
    assert total == 2
    assert len(items) == 1
    items2, total2 = service.list_users(keyword="王", page=1, page_size=20)
    assert total2 == 1
    assert items2[0]["username"] == "teacher01"


def test_update_user_fields_and_password_reset(fakes):
    service = _service(fakes)
    created = _create(service)
    admin_id = created["id"]
    old_hash = created["password_hash"]

    updated = service.update_user(
        actor_admin_id=ADMIN_ID,
        admin_id=admin_id,
        display_name="新名字",
        permissions=["users", "users"],
        password="newsecret",
    )
    assert updated["display_name"] == "新名字"
    assert updated["permissions"] == ["users"]
    assert updated["password_hash"] != old_hash
    assert fakes["hasher"].verify("newsecret", updated["password_hash"])
    assert any(entry["action"] == "user.update" for entry in fakes["audits"].entries)


def test_disable_writes_disable_audit(fakes):
    service = _service(fakes)
    admin_id = _create(service)["id"]
    service.update_user(
        actor_admin_id=ADMIN_ID, admin_id=admin_id, is_active=False
    )
    assert fakes["users"].get(admin_id)["is_active"] is False
    assert any(entry["action"] == "user.disable" for entry in fakes["audits"].entries)


def test_delete_user_writes_audit(fakes):
    service = _service(fakes)
    admin_id = _create(service)["id"]
    service.delete_user(actor_admin_id=ADMIN_ID, admin_id=admin_id)
    assert fakes["users"].get(admin_id) is None
    assert any(entry["action"] == "user.delete" for entry in fakes["audits"].entries)


def test_builtin_admin_cannot_be_deleted(fakes):
    """核心保护：内置 admin 账号不可删除，且不产生任何删账号审计。"""
    service = _service(fakes)
    with pytest.raises(ConflictException, match="admin 不可删除"):
        service.delete_user(actor_admin_id=ADMIN_ID, admin_id=ADMIN_ID)
    assert fakes["users"].get(ADMIN_ID) is not None
    assert not any(entry["action"] == "user.delete" for entry in fakes["audits"].entries)


def test_builtin_admin_cannot_be_disabled(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException, match="不能停用"):
        service.update_user(
            actor_admin_id=ADMIN_ID, admin_id=ADMIN_ID, is_active=False
        )
    assert fakes["users"].get(ADMIN_ID)["is_active"] is True


def test_cannot_delete_current_login_account(fakes):
    service = _service(fakes)
    admin_id = _create(service)["id"]
    with pytest.raises(ConflictException, match="当前登录"):
        service.delete_user(actor_admin_id=admin_id, admin_id=admin_id)
    assert fakes["users"].get(admin_id) is not None


def test_missing_user_returns_not_found(fakes):
    service = _service(fakes)
    with pytest.raises(NotFoundException):
        service.update_user(actor_admin_id=ADMIN_ID, admin_id="adm_missing", is_active=False)
    with pytest.raises(NotFoundException):
        service.delete_user(actor_admin_id=ADMIN_ID, admin_id="adm_missing")
