"""多轮检索查询补全的纯函数测试。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.models import ConversationMessage
from contexts.teaching_assistant.domain.query import (
    build_retrieval_query,
    last_user_question,
    needs_history_context,
    residual_content,
    topic_anchor,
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
    assert needs_history_context("什么是知识图谱？") is False
    assert needs_history_context("如何构建知识图谱") is False
    assert needs_history_context("这门课程适合零基础吗") is False
    assert needs_history_context("") is False


def test_predicate_first_short_question_needs_history():
    """省略主语的谓语开头问句（截图里的 "有什么作用" 属于这类）。"""
    assert needs_history_context("有什么作用") is True
    assert needs_history_context("有什么用") is True
    assert needs_history_context("能做什么") is True
    assert needs_history_context("怎么用") is True
    assert needs_history_context("为什么") is True
    assert needs_history_context("举例呢") is True


def test_generic_follow_up_word_needs_history():
    assert needs_history_context("有什么优点和缺点") is True
    assert needs_history_context("有什么区别") is True
    assert needs_history_context("举个例子") is True


def test_predicate_prefixed_with_topic_is_not_rewritten():
    """带主题的问句即使谓语开头也不补全，避免把上一轮话题带进来。"""
    assert needs_history_context("如何构建知识图谱") is False


def test_question_with_topic_and_generic_word_is_self_contained():
    """截图里的坑：`MVC架构有什么优点` 自带主题，不能判成追问，否则它当不了锚点。"""
    assert needs_history_context("MVC架构有什么优点") is False
    assert needs_history_context("知识图谱有什么优点") is False
    assert needs_history_context("MVC 的缺点是什么") is False
    assert residual_content("MVC架构有什么优点") == "MVC架构"


def test_follow_up_after_topic_question_is_rewritten():
    """主题句之后问 `有什么作用`，必须能锚定到 MVC。"""
    history = [_msg("user", "MVC架构有什么优点", index=1)]
    assert topic_anchor(history) == "MVC架构有什么优点"
    assert build_retrieval_query("有什么作用", history) == "MVC架构有什么优点 有什么作用"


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


def test_chained_follow_up_anchors_to_last_self_contained_question():
    """连续追问（截图里的 有什么作用 → 有什么优点）要锚定更早的主题句。"""
    history = [
        _msg("user", "MCP 是什么？", index=1),
        _msg("assistant", "MCP 是标准化外部能力协议。", index=2),
        _msg("user", "有什么作用", index=3),
        _msg("assistant", "作用是标准化接入外部能力。", index=4),
    ]
    assert topic_anchor(history) == "MCP 是什么？"
    assert build_retrieval_query("有什么优点", history) == "MCP 是什么？ 有什么优点"


def test_all_follow_up_history_is_not_concatenated():
    """历史里全是追问句时不拼接，避免两条无主语查询互相稀释。"""
    history = [_msg("user", "有什么作用", index=1)]
    assert topic_anchor(history) == ""
    assert build_retrieval_query("有什么优点", history) == "有什么优点"


def test_last_user_question_ignores_assistant_tail():
    history = [
        _msg("user", "第一个问题", index=1),
        _msg("assistant", "回答", index=2),
        _msg("user", "第二个问题", index=3),
        _msg("assistant", "再回答", index=4),
    ]
    assert last_user_question(history) == "第二个问题"
