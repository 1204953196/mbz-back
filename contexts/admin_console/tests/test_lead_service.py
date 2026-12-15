"""营销线索只读用例单测：枚举校验 / 筛选 / 时间边界 / 分页。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from contexts.admin_console.application.lead_service import (
    LeadService,
    require_lead_channel,
    require_lead_status,
)
from contexts.admin_console.interface.schemas import lead_payload
from contexts.admin_console.tests.conftest import FakeLeadRepository
from shared.common.exception.base import BadRequestException, BusinessRuleViolationException
from shared.common.util.date_util import utcnow


def _row(lead_id: str, **overrides):
    row = {
        "lead_id": lead_id,
        "phone": "13800008000",
        "wechat": None,
        "intent_subject": "后端开发",
        "intent_position": None,
        "channel": "web",
        "status": "new",
        "vip_reported": True,
        "created_at": utcnow(),
    }
    row.update(overrides)
    return row


def _service(rows=None):
    leads = FakeLeadRepository(rows if rows is not None else [])
    return LeadService(leads=leads), leads


def test_require_lead_status_and_channel():
    assert require_lead_status("new") == "new"
    assert require_lead_channel("web") == "web"
    with pytest.raises(BusinessRuleViolationException):
        require_lead_status("unknown")
    with pytest.raises(BusinessRuleViolationException):
        require_lead_channel("unknown")


def test_list_leads_filters_and_pagination():
    now = utcnow()
    rows = [
        _row("lead_a", status="new", channel="web", created_at=now - timedelta(days=2)),
        _row("lead_b", status="following", channel="wechat", created_at=now - timedelta(days=1)),
        _row("lead_c", status="new", channel="web", created_at=now),
    ]
    service, _ = _service(rows)

    items, total = service.list_leads()
    assert total == 3
    assert [item.lead_id for item in items] == ["lead_c", "lead_b", "lead_a"]

    items, total = service.list_leads(status="new")
    assert total == 2 and {item.lead_id for item in items} == {"lead_a", "lead_c"}

    items, total = service.list_leads(channel="wechat")
    assert total == 1 and items[0].lead_id == "lead_b"

    items, total = service.list_leads(page=1, page_size=1)
    assert total == 3 and len(items) == 1 and items[0].lead_id == "lead_c"


def test_list_leads_time_boundary():
    now = utcnow()
    rows = [
        _row("lead_old", created_at=now - timedelta(days=3)),
        _row("lead_new", created_at=now - timedelta(hours=1)),
    ]
    service, _ = _service(rows)
    items, total = service.list_leads(start_time=(now - timedelta(days=1)).isoformat())
    assert total == 1 and items[0].lead_id == "lead_new"
    items, total = service.list_leads(end_time=(now - timedelta(days=1)).isoformat())
    assert total == 1 and items[0].lead_id == "lead_old"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": 0},
        {"page_size": 101},
        {"status": "bad"},
        {"channel": "bad"},
        {"start_time": "not-a-date"},
    ],
)
def test_list_leads_rejects_invalid_params(kwargs):
    service, _ = _service([])
    with pytest.raises((BadRequestException, BusinessRuleViolationException)):
        service.list_leads(**kwargs)


def test_list_leads_rejects_reversed_time_range():
    service, _ = _service([])
    now = utcnow()
    with pytest.raises(BadRequestException):
        service.list_leads(
            start_time=now.isoformat(),
            end_time=(now - timedelta(days=1)).isoformat(),
        )


def test_lead_payload_masks_contacts():
    row = _row(
        "lead_mask",
        phone="13812345678",
        wechat="wxid_abc01",
        created_at=utcnow(),
    )
    service, _ = _service([row])
    item, _ = service.list_leads()
    payload = lead_payload(item[0])
    assert payload["leadId"] == "lead_mask"
    assert payload["phone"] == "138****5678"
    assert payload["wechat"] == "wx***01"
    assert payload["vipReported"] is True
    assert payload["intentSubject"] == "后端开发"


def test_lead_payload_wechat_falls_back_to_phone():
    rows = [
        _row("lead_phone_only", phone="13812345678", wechat=None, created_at=utcnow()),
        _row(
            "lead_same_as_phone", phone="13812345678", wechat="13812345678",
            created_at=utcnow(),
        ),
    ]
    service, _ = _service(rows)
    items, _ = service.list_leads()
    payloads = {payload["leadId"]: payload for payload in map(lead_payload, items)}
    assert payloads["lead_phone_only"]["wechat"] == "138****5678"
    assert payloads["lead_same_as_phone"]["wechat"] == "138****5678"
