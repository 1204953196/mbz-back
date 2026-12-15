"""线索仓储测试：真实 MySQL 测试库，验证只读筛选 / 排序 / 分页。

测试结束清理自己写入的行，不碰开发库，也不依赖其它 context 的写入用例。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete

from contexts.admin_console.infrastructure.repositories import SqlLeadRepository
from shared.common.util.date_util import utcnow
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.session import get_session_factory

factory = get_session_factory()

LEAD_IDS = ["lead_it_a", "lead_it_b", "lead_it_c"]


def _seed() -> None:
    now = utcnow()
    with factory() as session:
        session.execute(delete(Lead).where(Lead.id.in_(LEAD_IDS)))
        session.add_all(
            [
                Lead(
                    id=LEAD_IDS[0], conversation_id="conv_it_lead", phone="13800008000",
                    wechat=None, intent_subject="后端开发", intent_position=None,
                    channel="web", status="new", vip_reported=True,
                    created_at=now - timedelta(days=2),
                ),
                Lead(
                    id=LEAD_IDS[1], conversation_id="conv_it_lead", phone=None,
                    wechat="wxid_abc01", intent_subject="前端开发", intent_position=None,
                    channel="wechat", status="following", vip_reported=False,
                    created_at=now - timedelta(days=1),
                ),
                Lead(
                    id=LEAD_IDS[2], conversation_id="conv_it_lead", phone="13900009000",
                    wechat=None, intent_subject="后端开发", intent_position="后端工程师",
                    channel="web", status="converted", vip_reported=True,
                    created_at=now,
                ),
            ]
        )
        session.commit()


def _cleanup() -> None:
    with factory() as session:
        session.execute(delete(Lead).where(Lead.id.in_(LEAD_IDS)))
        session.commit()


@pytest.fixture
def seeded(engine):
    _seed()
    try:
        yield
    finally:
        _cleanup()


def test_list_leads_order_filters_and_pagination(seeded):
    repo = SqlLeadRepository(factory)

    items, total = repo.list_leads()
    assert total == 3
    assert [item.lead_id for item in items] == [
        LEAD_IDS[2], LEAD_IDS[1], LEAD_IDS[0]
    ]

    items, total = repo.list_leads(status="new")
    assert total == 1 and items[0].lead_id == LEAD_IDS[0]

    items, total = repo.list_leads(channel="wechat")
    assert total == 1 and items[0].wechat == "wxid_abc01"

    items, total = repo.list_leads(status="converted")
    assert total == 1 and items[0].lead_id == LEAD_IDS[2]

    items, total = repo.list_leads(page=1, page_size=2)
    assert total == 3 and len(items) == 2
    items, total = repo.list_leads(page=2, page_size=2)
    assert total == 3 and len(items) == 1 and items[0].lead_id == LEAD_IDS[0]


def test_list_leads_time_filters(seeded):
    repo = SqlLeadRepository(factory)
    now = utcnow()
    items, total = repo.list_leads(start_at=now - timedelta(hours=12))
    assert total == 1 and items[0].lead_id == LEAD_IDS[2]
    items, total = repo.list_leads(end_at=now - timedelta(days=1, hours=12))
    assert total == 1 and items[0].lead_id == LEAD_IDS[0]


def test_repository_returns_raw_contacts(seeded):
    """仓储不做脱敏：脱敏由接口层负责。"""
    repo = SqlLeadRepository(factory)
    items, _ = repo.list_leads(status="new")
    assert items[0].phone == "13800008000"
