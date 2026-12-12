"""多轮检索查询补全的纯函数测试。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.models import ConversationMessage
from contexts.teaching_assistant.domain.query import (
    build_retrieval_query,
    last_user_question,
    needs_history_context,
)


def _msg(role: str, text: str, *, index: int = 0) -> ConversationMessage:
    return ConversationMessage(
        message_id=f"msg_{index}",
        conversation_id="conv_1",
        user_id="stu_1",
        role=role,
        message=text,
        sources=[] if role == "assistant" else None,
    )


HISTORY = [
    _msg("user", "LangGraph 是什么？", index=1),
    _msg("assistant", "是构建有状态多步骤 Agent 的框架。", index=2),
]


def test_pronoun_question_needs_history_context():
    assert needs_history_context("它有什么优点？") is True
    assert needs_history_context("这个和 MCP 有什么区别？") is True
    assert needs_history_context("刚才说的那个呢？") is True


def test_standalone_question_does_not_need_history():
    assert needs_history_context("MCP 是什么？") is False
    assert needs_history_context("什么是 MVC 架构？") is False
    assert needs_history_context("") is False


def test_follow_up_query_is_prefixed_with_previous_question():
    assert build_retrieval_query("它有什么优点？", HISTORY) == "LangGraph 是什么？ 它有什么优点？"


def test_standalone_query_is_untouched():
    assert build_retrieval_query("MCP 是什么？", HISTORY) == "MCP 是什么？"


def test_no_history_returns_question_as_is():
    assert build_retrieval_query("它有什么优点？", []) == "它有什么优点？"
    assert build_retrieval_query("它有什么优点？", None) == "它有什么优点？"


def test_history_without_user_message_falls_back():
    history = [_msg("assistant", "只有助教消息。", index=1)]
    assert last_user_question(history) == ""
    assert build_retrieval_query("它有什么优点？", history) == "它有什么优点？"


def test_repeated_question_is_not_duplicated():
    assert build_retrieval_query("它是什么？", [_msg("user", "它是什么？")]) == "它是什么？"


def test_last_user_question_ignores_assistant_tail():
    history = [
        _msg("user", "第一个问题", index=1),
        _msg("assistant", "回答", index=2),
        _msg("user", "第二个问题", index=3),
        _msg("assistant", "再回答", index=4),
    ]
    assert last_user_question(history) == "第二个问题"
