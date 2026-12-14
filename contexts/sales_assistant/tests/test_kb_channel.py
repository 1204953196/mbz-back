"""D-20 双通道回归：已审核 FAQ 直答优先，未命中才走 kb 向量通道。

背景：营销侧「FAQ 直答 → sales_kb 向量检索 → 兜底」这条链曾没有一条测试。
两个具体缺陷都靠这里钉住：
1) faq_then_kb 以 (turn, state) 调用两个解析器，而 KbAnswers.resolve 曾只收一个
   参数 —— FAQ 未命中（也就是 kb 通道）会直接 TypeError；
2) kb 命中后 sourceType=kb 的来源明细落库路径完全没人验证过。

这里覆盖三段：通道顺序、kb 命中的来源明细、来源明细落进 sales_messages.sources。
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from sqlalchemy.orm import sessionmaker

from contexts.sales_assistant.application.chat import ChatTurn, SalesChat
from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from contexts.sales_assistant.infrastructure.kb_answers import KbAnswers
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from contexts.sales_assistant.interface.dependencies import faq_then_kb
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.memory.in_memory import InMemoryStore

CONV = "conv_kb_channel_1"
DOC_ID = "kbd_123456789abc"


def _hit(text: str, score: float = 0.8) -> dict:
    """一条命中片段（形状与 RetrievalPort.search 返回一致）。"""
    return {
        "text": text,
        "score": score,
        "metadata": {
            "documentId": DOC_ID,
            "title": "课程价格与课时速查表",
            "headingPath": "第 1 章 > 1.1 小节",
        },
    }


class _Retrieval:
    """假检索器：固定返回若干命中，并记录调用参数。"""

    def __init__(self, hits: list[dict] | None = None) -> None:
        self.hits = hits or []
        self.calls: list[tuple[str, int, str]] = []

    def search(self, query, top_k, collection, threshold=None):
        self.calls.append((query, top_k, collection))
        return list(self.hits)


# --------------------------------------------------------------------------
# 1) 通道顺序
# --------------------------------------------------------------------------
def test_faq_hit_stops_before_kb_channel():
    """FAQ 直答命中时不再走 kb 通道。"""
    faq = Mock(resolve=Mock(return_value=FaqAnswer("FAQ 直答", "可以开发票吗？")))
    kb = Mock(resolve=Mock(return_value=FaqAnswer("kb 答案", "课程价格与课时速查表", source_type="kb")))
    resolve = faq_then_kb(faq.resolve, kb.resolve)

    answer = resolve(ChatTurn(CONV, "能开发票吗？"), None)

    assert answer.title == "可以开发票吗？"
    kb.resolve.assert_not_called()


def test_faq_miss_falls_through_to_kb_channel():
    """FAQ 未命中才走 kb 通道（FAQ 未命中时 title 为空）。"""
    faq = Mock(resolve=Mock(return_value=FaqAnswer("这个细节我现在还确认不了。", None)))
    kb = Mock(resolve=Mock(return_value=FaqAnswer("kb 答案", "课程价格与课时速查表", source_type="kb")))
    resolve = faq_then_kb(faq.resolve, kb.resolve)

    answer = resolve(ChatTurn(CONV, "课时是多少？"), None)

    kb.resolve.assert_called_once()
    assert answer.title == "课程价格与课时速查表"
    assert answer.source_type == "kb"


def test_real_kb_answers_accept_the_turn_shape():
    """回归：KbAnswers.resolve 曾只收 query，双通道以 (turn, state) 调用会 TypeError。"""
    retrieval = _Retrieval([_hit("课时：每班 16 课时")])
    kb = KbAnswers(retrieval, threshold=0.35, top_k=5)
    resolve = faq_then_kb(lambda turn, state: FaqAnswer("还没命中"), kb.resolve)

    answer = resolve(ChatTurn(CONV, "课时是多少？"), None)

    assert answer.source_type == "kb"
    assert answer.source_ref is not None
    assert answer.source_ref["documentId"] == DOC_ID
    assert retrieval.calls == [("课时是多少？", 5, "sales_kb")]


def test_kb_answers_declines_without_inventing():
    """kb 没命中时用既有兜底话术，不编造来源。"""
    kb = KbAnswers(_Retrieval([]), threshold=0.35, top_k=5)

    answer = kb.resolve(ChatTurn(CONV, "宿舍床位怎么分？"), None)

    assert answer.title is None
    assert "工作人员" in answer.reply


def test_kb_omits_editorial_notes_and_preserves_useful_conditions():
    text = "根据资料说，周末可以预约。\n来源：资料《预约说明》\n资料显示，具体时段由指导老师确认。"
    answer = KbAnswers(_Retrieval([_hit(text)])).resolve("周末能预约吗？")
    assert answer.reply == "周末可以预约。\n具体时段由指导老师确认。"
    assert answer.title == "课程价格与课时速查表"
    assert answer.source_ref["documentId"] == DOC_ID
    assert "工作人员" in KbAnswers(_Retrieval([_hit("来源：FAQ《报名》")])).resolve("报名").reply


@pytest.mark.parametrize("prefix", [
    "根据资料说", "资料中提到，", "据课程资料介绍，", "根据现有资料中的说明，", "根据知识库显示：",
])
def test_kb_removes_attribution_without_removing_enrollment_requirements(prefix):
    body = "请根据报名资料填写姓名。具体时间以合同为准。"
    answer = KbAnswers(_Retrieval([_hit(prefix + body)])).resolve("怎么报名？")
    assert answer.reply == body


# --------------------------------------------------------------------------
# 2) 组装来源明细
# --------------------------------------------------------------------------
def test_sales_chat_builds_kb_sources_for_save_turn():
    """kb 命中时，落库第三参是带 sourceType=kb 的来源明细数组，不是纯标题。"""
    llm = FakeLLMAdapter(default_response='{"intent":"enrollment_faq"}')
    courses = Mock()
    memory = InMemoryStore()
    save = Mock()
    faq = Mock(
        return_value=FaqAnswer(
            "每班 16 课时",
            "课程价格与课时速查表",
            source_type="kb",
            source_ref={"documentId": DOC_ID, "headingPath": "第 1 章", "score": 0.8},
        )
    )
    chat = SalesChat(
        SalesLanguage(llm),
        courses,
        memory,
        faq=faq,
        capture=Mock(return_value=("", None)),
        save_turn=save,
    )

    result = chat.chat(ChatTurn(CONV, "课时是多少？"))

    assert result.sources
    assert result.sources[0]["sourceType"] == "kb"
    assert result.sources[0]["documentId"] == DOC_ID
    saved_sources = save.call_args.args[2]
    assert saved_sources[0]["sourceType"] == "kb"


# --------------------------------------------------------------------------
# 3) 来源明细落库（不改表结构，只是 sources 元素多一个 sourceType）
# --------------------------------------------------------------------------
def test_kb_source_is_persisted_in_sales_messages(sales_db):
    """sourceType=kb 的来源明细要落进 sales_messages.sources。"""
    source = {
        "sourceType": "kb",
        "title": "课程价格与课时速查表",
        "documentId": DOC_ID,
        "headingPath": "第 1 章",
        "score": 0.8,
    }
    with sessionmaker(sales_db)() as db:
        ConversationRepository(db).save_turn(
            ChatTurn(CONV, "课时是多少？"), "每班 16 课时", [source]
        )
        rows = ConversationRepository(db).history(CONV)

    assistant = [row for row in rows if row.role == "assistant"]
    assert len(assistant) == 1
    assert assistant[0].sources == [source]
    user = [row for row in rows if row.role == "user"]
    assert user[0].sources is None
