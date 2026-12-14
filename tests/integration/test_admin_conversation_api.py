"""后台会话管理接口冒烟：登录鉴权 / 错误码 / D-17 分表隔离 / CRUD。

放在 tests/integration（而非 contexts/admin_console/tests），避免 import-linter
把 api.main 聚合其它 context 的传递依赖误判为 admin_console 越界。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from api.main import app
from contexts.admin_console.infrastructure.passwords import Pbkdf2PasswordHasher
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import new_admin_id
from shared.infrastructure.db.models.admin import AdminUser
from shared.infrastructure.db.models.sales_messages import SalesMessage
from shared.infrastructure.db.session import get_session_factory

client = TestClient(app)
factory = get_session_factory()

CONV_SALES = "conv_api_sales"
MSG_IDS = ["msg_api_s1", "msg_api_s2"]


@pytest.fixture
def seeded():
    now = utcnow()
    with factory() as session:
        session.execute(delete(SalesMessage).where(SalesMessage.conversation_id == CONV_SALES))
        session.add_all(
            [
                SalesMessage(
                    id=MSG_IDS[0], conversation_id=CONV_SALES, user_id="stu_api_a",
                    role="user", message="API测试首问", created_at=now - timedelta(days=1),
                ),
                SalesMessage(
                    id=MSG_IDS[1], conversation_id=CONV_SALES, user_id="stu_api_a",
                    role="assistant", message="API测试回答", created_at=now,
                ),
            ]
        )
        session.commit()
    yield
    with factory() as session:
        session.execute(delete(SalesMessage).where(SalesMessage.conversation_id == CONV_SALES))
        session.execute(
            delete(AdminUser).where(
                AdminUser.username.in_(["conv_api_admin", "conv_api_no_perm"])
            )
        )
        session.commit()


def _make_admin(username: str, permissions: list[str]) -> dict:
    with factory() as session:
        session.add(
            AdminUser(
                id=new_admin_id(), username=username,
                password_hash=Pbkdf2PasswordHasher().hash("Passw0rd!"),
                display_name="会话接口测试", permissions=list(permissions), is_active=True,
            )
        )
        session.commit()
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": username, "password": "Passw0rd!"},
    )
    assert resp.status_code == 200, resp.text
    return {"X-Admin-Token": str(resp.json()["data"]["token"])}


def test_list_and_detail(seeded):
    headers = _make_admin("conv_api_admin", ["sales.conversations", "teaching.conversations"])

    resp = client.get("/api/v1/admin/conversations?assistantType=sales", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0 and body["message"] == "ok"
    assert set(body["data"]) == {"items", "total", "page", "pageSize"}
    assert body["data"]["total"] >= 1
    item = next(i for i in body["data"]["items"] if i["conversationId"] == CONV_SALES)
    assert item["assistantType"] == "sales"
    assert item["messageCount"] == 2
    assert item["firstQuestion"] == "API测试首问"

    resp = client.get(
        f"/api/v1/admin/conversations/{CONV_SALES}/messages?assistantType=sales",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["total"] == 2

    # 同一会话 ID 在 teaching 表下查不到（D-17 分表隔离）
    resp = client.get(
        f"/api/v1/admin/conversations/{CONV_SALES}/messages?assistantType=teaching",
        headers=headers,
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["total"] == 0

    # 冻结兼容别名
    resp = client.get("/api/v1/admin/sales/conversations", headers=headers)
    assert resp.status_code == 200, resp.text


def test_auth_and_validation(seeded):
    headers = _make_admin("conv_api_admin", ["sales.conversations", "teaching.conversations"])

    resp = client.get("/api/v1/admin/conversations?assistantType=sales")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100

    resp = client.get(
        "/api/v1/admin/conversations?assistantType=sales&pageSize=999", headers=headers
    )
    assert resp.status_code == 400
    assert resp.json()["code"] == 40000

    resp = client.get("/api/v1/admin/conversations?assistantType=other", headers=headers)
    assert resp.status_code == 422  # BusinessRuleViolationException 映射 422


def test_create_append_delete(seeded):
    headers = _make_admin("conv_api_admin", ["sales.conversations", "teaching.conversations"])

    resp = client.post(
        "/api/v1/admin/conversations",
        headers=headers,
        json={"assistantType": "sales", "role": "user", "message": "后台新增", "userId": "stu_api_x"},
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()["data"]
    assert created["conversationId"].startswith("conv_")
    assert created["messageId"].startswith("msg_")
    conv_id = created["conversationId"]

    resp = client.post(
        f"/api/v1/admin/conversations/{conv_id}/messages?assistantType=sales",
        headers=headers,
        json={"role": "assistant", "message": "收到"},
    )
    assert resp.status_code == 200, resp.text
    append = resp.json()["data"]

    resp = client.delete(
        f"/api/v1/admin/conversations/messages/{append['messageId']}?assistantType=sales",
        headers=headers,
    )
    assert resp.status_code == 200, resp.text

    resp = client.delete(
        f"/api/v1/admin/conversations/{conv_id}?assistantType=sales", headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["deleted"] == 1

    resp = client.delete(
        "/api/v1/admin/conversations/conv_not_exist?assistantType=sales", headers=headers
    )
    assert resp.status_code == 404
    assert resp.json()["code"] == 40400


def test_no_function_permission_required(seeded):
    """会话管理登录后即可使用，不按 adminPermission 拦截。"""
    no_perm = _make_admin("conv_api_no_perm", [])
    resp = client.get("/api/v1/admin/conversations?assistantType=teaching", headers=no_perm)
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == 0
