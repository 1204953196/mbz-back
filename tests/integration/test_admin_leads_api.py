"""后台营销线索只读接口冒烟：权限 / 脱敏 / 筛选 / 分页 / 参数校验。"""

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
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.session import get_session_factory

client = TestClient(app)
factory = get_session_factory()

LEAD_IDS = ["lead_api_a", "lead_api_b"]
ADMINS = ["lead_api_admin", "lead_api_no_perm"]


@pytest.fixture
def seeded(engine):
    now = utcnow()
    with factory() as session:
        session.execute(delete(Lead).where(Lead.id.in_(LEAD_IDS)))
        session.add_all(
            [
                Lead(
                    id=LEAD_IDS[0], conversation_id="conv_api_lead", phone="13812345678",
                    wechat="wxid_abc01", intent_subject="后端开发", intent_position=None,
                    channel="web", status="new", vip_reported=True,
                    created_at=now - timedelta(days=1),
                ),
                Lead(
                    id=LEAD_IDS[1], conversation_id="conv_api_lead", phone=None,
                    wechat=None, intent_subject="前端开发", intent_position=None,
                    channel="wechat", status="following", vip_reported=False,
                    created_at=now,
                ),
            ]
        )
        session.commit()
    yield
    with factory() as session:
        session.execute(delete(Lead).where(Lead.id.in_(LEAD_IDS)))
        session.execute(delete(AdminUser).where(AdminUser.username.in_(ADMINS)))
        session.commit()


def _make_admin(username: str, permissions: list[str]) -> dict:
    with factory() as session:
        session.add(
            AdminUser(
                id=new_admin_id(), username=username,
                password_hash=Pbkdf2PasswordHasher().hash("Passw0rd!"),
                display_name="线索接口测试", permissions=list(permissions), is_active=True,
            )
        )
        session.commit()
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": username, "password": "Passw0rd!"},
    )
    assert resp.status_code == 200, resp.text
    return {"X-Admin-Token": str(resp.json()["data"]["token"])}


def test_list_leads_masks_contacts_and_filters(seeded):
    headers = _make_admin("lead_api_admin", ["sales.leads"])

    resp = client.get("/api/v1/admin/sales/leads", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0 and body["message"] == "ok"
    data = body["data"]
    assert set(data) == {"items", "total", "page", "pageSize"}
    assert data["total"] == 2
    assert data["page"] == 1 and data["pageSize"] == 20
    assert [item["leadId"] for item in data["items"]] == [LEAD_IDS[1], LEAD_IDS[0]]

    masked = next(item for item in data["items"] if item["leadId"] == LEAD_IDS[0])
    assert masked["phone"] == "138****5678"
    assert masked["wechat"] == "wx***01"
    assert masked["vipReported"] is True
    assert masked["intentSubject"] == "后端开发"
    assert masked["channel"] == "web" and masked["status"] == "new"
    # 完整联系方式绝不能出现在响应里
    assert "13812345678" not in resp.text
    assert "wxid_abc01" not in resp.text

    empty = next(item for item in data["items"] if item["leadId"] == LEAD_IDS[1])
    assert empty["phone"] == "" and empty["wechat"] == ""

    resp = client.get(
        "/api/v1/admin/sales/leads?status=following", headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["total"] == 1
    assert resp.json()["data"]["items"][0]["leadId"] == LEAD_IDS[1]

    resp = client.get("/api/v1/admin/sales/leads?channel=web", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["total"] == 1
    assert resp.json()["data"]["items"][0]["leadId"] == LEAD_IDS[0]

    resp = client.get(
        "/api/v1/admin/sales/leads?page=1&pageSize=1", headers=headers
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["total"] == 2
    assert len(resp.json()["data"]["items"]) == 1


def test_leads_require_permission_and_auth(seeded):
    resp = client.get("/api/v1/admin/sales/leads")
    assert resp.status_code == 401
    assert resp.json()["code"] == 40100

    headers = _make_admin("lead_api_no_perm", [])
    resp = client.get("/api/v1/admin/sales/leads", headers=headers)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40300


def test_leads_reject_invalid_params(seeded):
    headers = _make_admin("lead_api_admin", ["sales.leads"])

    resp = client.get("/api/v1/admin/sales/leads?status=bad", headers=headers)
    assert resp.status_code == 422

    resp = client.get("/api/v1/admin/sales/leads?channel=bad", headers=headers)
    assert resp.status_code == 422

    resp = client.get("/api/v1/admin/sales/leads?pageSize=999", headers=headers)
    assert resp.status_code == 400

    resp = client.get(
        "/api/v1/admin/sales/leads?startTime=not-a-date", headers=headers
    )
    assert resp.status_code == 400
