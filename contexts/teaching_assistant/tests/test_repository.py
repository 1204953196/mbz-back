"""teaching_messages 仓库集成测试（真实 MySQL 8）。"""

from __future__ import annotations

from uuid import uuid4

from contexts.teaching_assistant.domain.models import ConversationMessage
from contexts.teaching_assistant.infrastructure.repository import SqlAlchemyConversationRepository


def _message(
    *,
    conversation_id: str,
    student_id: str,
    role: str,
    text: str,
    sources: list[dict] | None = None,
) -> ConversationMessage:
    return ConversationMessage(
        message_id=f"msg_{uuid4().hex[:12]}",
        conversation_id=conversation_id,
        user_id=student_id,
        role=role,
        message=text,
        sources=sources,
    )


def test_save_and_list_messages(db_session):
    repository = SqlAlchemyConversationRepository(db_session)
    student_id = f"stu_{uuid4().hex[:12]}"
    conversation_id = f"conv_{uuid4().hex[:12]}"
    repository.save_messages(
        [
            _message(
                conversation_id=conversation_id,
                student_id=student_id,
                role="user",
                text="什么是闭包？",
            ),
            _message(
                conversation_id=conversation_id,
                student_id=student_id,
                role="assistant",
                text="闭包是函数和其词法环境的组合。",
                sources=[
                    {
                        "chapterId": "cha_1",
                        "title": "函数",
                        "headingPath": "第2章 > 作用域",
                        "text": "闭包...",
                        "score": 0.9,
                    }
                ],
            ),
        ]
    )
    messages, total = repository.list_messages(
        conversation_id=conversation_id, student_id=student_id
    )
    assert total == 2
    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[0].sources is None
    assert messages[1].sources[0]["chapterId"] == "cha_1"


def test_list_messages_filters_by_student(db_session):
    repository = SqlAlchemyConversationRepository(db_session)
    conversation_id = f"conv_{uuid4().hex[:12]}"
    student_a = f"stu_{uuid4().hex[:12]}"
    student_b = f"stu_{uuid4().hex[:12]}"
    repository.save_messages(
        [_message(conversation_id=conversation_id, student_id=student_a, role="user", text="A")]
    )
    repository.save_messages(
        [_message(conversation_id=conversation_id, student_id=student_b, role="user", text="B")]
    )
    messages, total = repository.list_messages(
        conversation_id=conversation_id, student_id=student_a
    )
    assert total == 1
    assert messages[0].user_id == student_a


def test_list_conversations_groups_by_conversation_id(db_session):
    repository = SqlAlchemyConversationRepository(db_session)
    student_id = f"stu_{uuid4().hex[:12]}"
    conversation_a = f"conv_{uuid4().hex[:12]}"
    conversation_b = f"conv_{uuid4().hex[:12]}"
    repository.save_messages(
        [
            _message(conversation_id=conversation_a, student_id=student_id, role="user", text="A1"),
            _message(conversation_id=conversation_a, student_id=student_id, role="assistant", text="A2"),
            _message(conversation_id=conversation_b, student_id=student_id, role="user", text="B1"),
        ]
    )
    summaries, total = repository.list_conversations(student_id=student_id)
    assert total == 2
    counts = {summary.conversation_id: summary.message_count for summary in summaries}
    assert counts[conversation_a] == 2
    assert counts[conversation_b] == 1


def test_list_messages_pagination_and_page_normalization(db_session):
    repository = SqlAlchemyConversationRepository(db_session)
    student_id = f"stu_{uuid4().hex[:12]}"
    conversation_id = f"conv_{uuid4().hex[:12]}"
    repository.save_messages(
        [
            _message(
                conversation_id=conversation_id,
                student_id=student_id,
                role="user",
                text=f"Q{index}",
            )
            for index in range(3)
        ]
    )
    first_page, total = repository.list_messages(
        conversation_id=conversation_id,
        student_id=student_id,
        page=0,
        page_size=1000,
    )
    second_page, _ = repository.list_messages(
        conversation_id=conversation_id,
        student_id=student_id,
        page=2,
        page_size=2,
    )
    assert total == 3
    assert len(first_page) == 3
    assert len(second_page) == 1
