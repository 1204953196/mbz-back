"""会话仓储集成测试：真实 MySQL 测试库，验证 D-17 分表 / 分组 / 筛选 / 分页。

测试结束清理自己写入的行，不碰开发库，也不依赖其它 context 的写入用例。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import delete

from contexts.admin_console.infrastructure.repositories import SqlConversationRepository
from shared.common.util.date_util import utcnow
from shared.infrastructure.db.models.sales_messages import SalesMessage
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.db.session import get_session_factory

factory = get_session_factory()

CONV_SALES = "conv_it_sales"
CONV_TEACH = "conv_it_teach"
USER_A = "stu_it_a"
USER_B = "stu_it_b"
MSG_IDS = [
    "msg_it_s1", "msg_it_s2", "msg_it_s3", "msg_it_s4",
    "msg_it_t1", "msg_it_t2",
]


def _seed() -> None:
    now = utcnow()
    with factory() as session:
        session.execute(delete(SalesMessage).where(SalesMessage.conversation_id == CONV_SALES))
        session.execute(delete(TeachingMessage).where(TeachingMessage.conversation_id == CONV_TEACH))
        session.add_all(
            [
                SalesMessage(
                    id="msg_it_s1", conversation_id=CONV_SALES, user_id=USER_A,
                    role="user", message="ZZIT发票怎么开", created_at=now - timedelta(days=2),
                ),
                SalesMessage(
                    id="msg_it_s2", conversation_id=CONV_SALES, user_id=USER_A,
                    role="assistant", message="可以开票", created_at=now - timedelta(days=2),
                ),
                SalesMessage(
                    id="msg_it_s3", conversation_id=CONV_SALES, user_id=USER_B,
                    role="user", message="课程有哪些", created_at=now,
                ),
                SalesMessage(
                    id="msg_it_s4", conversation_id=CONV_SALES, user_id=USER_B,
                    role="assistant", message="有 Go 课程", created_at=now,
                ),
                TeachingMessage(
                    id="msg_it_t1", conversation_id=CONV_TEACH, user_id=USER_A,
                    role="user", message="并发怎么学", created_at=now,
                ),
                TeachingMessage(
                    id="msg_it_t2", conversation_id=CONV_TEACH, user_id=USER_A,
                    role="assistant", message="看并发章节", created_at=now,
                ),
            ]
        )
        session.commit()


def _cleanup() -> None:
    with factory() as session:
        session.execute(delete(SalesMessage).where(SalesMessage.conversation_id == CONV_SALES))
        session.execute(delete(TeachingMessage).where(TeachingMessage.conversation_id == CONV_TEACH))
        session.commit()


@pytest.fixture
def seeded(engine):
    """engine 夹具负责建表（Base.metadata.create_all），再灌入测试数据。"""
    _seed()
    try:
        yield
    finally:
        _cleanup()


def test_list_conversations_group_by_and_filters(seeded):
    repo = SqlConversationRepository(factory)
    items, total = repo.list_conversations(assistant_type="sales")
    assert total == 2
    assert all(i.assistant_type == "sales" for i in items)
    first = next(i for i in items if i.message_count == 2 and i.user_id == USER_A)
    assert first.first_question == "ZZIT发票怎么开"

    items, total = repo.list_conversations(assistant_type="sales", keyword="ZZIT发票")
    assert total == 1
    assert items[0].user_id == USER_A
    assert items[0].message_count == 2, "关键字只筛会话，不改变会话的消息数统计"

    items, total = repo.list_conversations(assistant_type="sales", user_id=USER_B)
    assert total == 1
    assert items[0].first_question == "课程有哪些"

    items, total = repo.list_conversations(assistant_type="teaching")
    assert total == 1
    assert items[0].conversation_id == CONV_TEACH
    assert items[0].first_question == "并发怎么学"

    items, total = repo.list_conversations(assistant_type="sales", page=1, page_size=1)
    assert total == 2
    assert len(items) == 1


def test_list_messages_is_time_ordered_and_scoped(seeded):
    repo = SqlConversationRepository(factory)
    items, total = repo.list_messages(assistant_type="sales", conversation_id=CONV_SALES)
    assert total == 4
    assert [i.role for i in items][:2] == ["user", "assistant"]
    teaching, t_total = repo.list_messages(
        assistant_type="teaching", conversation_id=CONV_TEACH
    )
    assert t_total == 2
    assert all(i.assistant_type == "teaching" for i in teaching)


def test_add_delete_conversation_and_message(seeded):
    from contexts.admin_console.domain.models import ConversationMessage
    from shared.common.util.id_util import new_conversation_id, new_message_id

    repo = SqlConversationRepository(factory)
    conv = new_conversation_id()
    msg = ConversationMessage(
        message_id=new_message_id(), conversation_id=conv, assistant_type="sales",
        user_id="stu_it_tmp", role="user", message="临时消息", sources=None,
        created_at=utcnow(),
    )
    repo.add_message(msg)
    assert repo.get_message("sales", msg.message_id) is not None
    assert repo.delete_message("sales", msg.message_id) is True
    assert repo.delete_message("teaching", msg.message_id) is False, "assistant_type 选表防跨表误删"

    repo.add_message(msg)
    assert repo.delete_conversation("sales", conv) == 1
    assert repo.delete_conversation("sales", conv) == 0
