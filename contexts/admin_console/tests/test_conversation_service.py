"""会话管理用例单测：筛选 / 聚合 / 新增 / 删除 / 权限与异常路径。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from contexts.admin_console.application.conversation_service import (
    ConversationService,
    parse_time_boundary,
    require_assistant_type,
    require_page,
    require_role,
)
from contexts.admin_console.domain.models import ConversationMessage
from contexts.admin_console.tests.conftest import FakeAuditRepository, FakeConversationRepository
from shared.common.exception.base import (
    BadRequestException,
    BusinessRuleViolationException,
    NotFoundException,
)
from shared.common.util.date_util import from_iso, utcnow


def _message(conv, role, text, when, *, assistant_type="sales", user="stu_1", mid=None):
    return ConversationMessage(
        message_id=mid or f"msg_{conv}_{role}_{when.isoformat()}",
        conversation_id=conv,
        assistant_type=assistant_type,
        user_id=user,
        role=role,
        message=text,
        sources=None,
        created_at=when,
    )


def _service(rows=None):
    conversations = FakeConversationRepository(
        [FakeConversationRepository._to_row(row) for row in rows or []]
    )
    audits = FakeAuditRepository()
    service = ConversationService(conversations=conversations, audits=audits)
    return service, conversations, audits


# --- 纯函数校验 ---


def test_require_assistant_type():
    assert require_assistant_type("sales") == "sales"
    assert require_assistant_type("teaching") == "teaching"
    with pytest.raises(BusinessRuleViolationException):
        require_assistant_type("other")


def test_require_role():
    assert require_role("user") == "user"
    assert require_role("assistant") == "assistant"
    with pytest.raises(BusinessRuleViolationException):
        require_role("system")


def test_require_page():
    assert require_page(1, 20) == (1, 20)
    with pytest.raises(BadRequestException):
        require_page(0, 20)
    with pytest.raises(BadRequestException):
        require_page(1, 101)


def test_parse_time_boundary():
    assert parse_time_boundary(None) is None
    assert parse_time_boundary("2026-12-10T12:00:00+08:00") == from_iso(
        "2026-12-10T12:00:00+08:00"
    )
    with pytest.raises(BadRequestException):
        parse_time_boundary("not-a-date")


# --- 列表 / 聚合 ---


def test_list_conversations_groups_and_filters():
    now = utcnow()
    rows = [
        _message("conv_a", "user", "Python 怎么入门", now - timedelta(days=2)),
        _message("conv_a", "assistant", "从基础语法开始", now - timedelta(days=2)),
        _message("conv_b", "user", "课程能开发票吗", now),
        _message("conv_b", "assistant", "可以开票", now, user="stu_2"),
        _message("conv_c", "user", "Python 并发怎么学", now, assistant_type="teaching"),
    ]
    service, _, _ = _service(rows)

    items, total = service.list_conversations(assistant_type="sales")
    assert total == 2
    assert {i.conversation_id for i in items} == {"conv_a", "conv_b"}
    conv_a = next(i for i in items if i.conversation_id == "conv_a")
    assert conv_a.message_count == 2
    assert conv_a.first_question == "Python 怎么入门"

    items, total = service.list_conversations(assistant_type="sales", keyword="发票")
    assert total == 1
    assert items[0].conversation_id == "conv_b"

    items, total = service.list_conversations(assistant_type="sales", user_id="stu_2")
    assert total == 1
    assert items[0].conversation_id == "conv_b"

    items, total = service.list_conversations(assistant_type="teaching")
    assert total == 1
    assert items[0].conversation_id == "conv_c"

    # 时间范围只纳入 conv_b（now 当天）
    start = (now - timedelta(hours=1)).isoformat()
    items, total = service.list_conversations(assistant_type="sales", start_time=start)
    assert total == 1
    assert items[0].conversation_id == "conv_b"

    with pytest.raises(BadRequestException):
        service.list_conversations(
            assistant_type="sales",
            start_time=now.isoformat(),
            end_time=(now - timedelta(days=1)).isoformat(),
        )


def test_list_messages_pagination():
    now = utcnow()
    rows = [
        _message("conv_a", "user", f"问题{i}", now + timedelta(seconds=i))
        for i in range(5)
    ]
    service, _, _ = _service(rows)
    page1, total = service.list_messages(
        assistant_type="sales", conversation_id="conv_a", page=1, page_size=2
    )
    assert total == 5
    assert len(page1) == 2
    assert page1[0].message == "问题0"
    page3, _ = service.list_messages(
        assistant_type="sales", conversation_id="conv_a", page=3, page_size=2
    )
    assert len(page3) == 1
    assert page3[0].message == "问题4"


# --- 新增 / 追加 / 删除 ---


def test_create_conversation_generates_ids_and_audits():
    service, conversations, audits = _service()
    created = service.create_conversation(
        admin_id="adm_1",
        assistant_type="sales",
        role="user",
        message="  我想了解课程  ",
        user_id="stu_9",
    )
    assert created.conversation_id.startswith("conv_")
    assert created.message_id.startswith("msg_")
    assert created.message == "我想了解课程"
    assert len(conversations.rows) == 1
    assert len(audits.entries) == 1
    assert audits.entries[0]["action"] == "conversation.create"

    # 传入合法 conv_ ID 时用调用方 ID
    created2 = service.create_conversation(
        admin_id="adm_1",
        assistant_type="teaching",
        role="user",
        message="hello",
        conversation_id="conv_abcdef123456",
    )
    assert created2.conversation_id == "conv_abcdef123456"

    with pytest.raises(BadRequestException):
        service.create_conversation(
            admin_id="adm_1", assistant_type="sales", role="user", message="x",
            conversation_id="bad_id",
        )
    with pytest.raises(BadRequestException):
        service.create_conversation(
            admin_id="adm_1", assistant_type="sales", role="user", message="   ",
        )


def test_append_message_requires_existing_conversation():
    now = utcnow()
    service, conversations, _ = _service(
        [_message("conv_a", "user", "hi", now)]
    )
    created = service.append_message(
        admin_id="adm_1",
        assistant_type="sales",
        conversation_id="conv_a",
        role="assistant",
        message="你好",
    )
    assert created.conversation_id == "conv_a"
    assert len(conversations.rows) == 2

    with pytest.raises(NotFoundException):
        service.append_message(
            admin_id="adm_1",
            assistant_type="sales",
            conversation_id="conv_missing",
            role="assistant",
            message="x",
        )


def test_delete_conversation_and_message():
    now = utcnow()
    rows = [
        _message("conv_a", "user", "q1", now),
        _message("conv_a", "assistant", "a1", now),
        _message("conv_b", "user", "q2", now),
    ]
    service, conversations, audits = _service(rows)

    deleted = service.delete_conversation(
        admin_id="adm_1", assistant_type="sales", conversation_id="conv_a"
    )
    assert deleted == 2
    assert len(conversations.rows) == 1
    assert audits.entries[-1]["action"] == "conversation.delete"

    remaining_id = next(iter(conversations.rows))
    service.delete_message(
        admin_id="adm_1", assistant_type="sales", message_id=remaining_id
    )
    assert len(conversations.rows) == 0

    with pytest.raises(NotFoundException):
        service.delete_conversation(
            admin_id="adm_1", assistant_type="sales", conversation_id="conv_a"
        )
    with pytest.raises(NotFoundException):
        service.delete_message(
            admin_id="adm_1", assistant_type="sales", message_id="msg_missing"
        )
