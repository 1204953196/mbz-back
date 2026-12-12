"""在销售入口验证混合召回、拒答边界和来源记录。"""

import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure import hybrid_search
from contexts.sales_assistant.infrastructure.customer_questions import (
    UNSUPPORTED,
    CustomerLanguage,
    load_questions,
)
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.kb_answers import KbAnswers
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from shared.infrastructure.db.models import SalesMessage
from shared.infrastructure.llm.fake import FakeLLMAdapter

INVOICE = "可以开发票吗？"
FLEXIBLE = "我时间不固定（在职/实习），能学吗？"
PRICE = "学费多少钱？怎么收费？"
BEGINNER = "课程适合零基础吗？"
PARAPHRASES = json.loads(
    (Path(__file__).with_name("fixtures") / "student_faq_paraphrases.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize(("title", "question"), PARAPHRASES.items(), ids=PARAPHRASES)
def test_paraphrases_without_local_model(title, question):
    result = CustomerLanguage(OfflineSalesModel(), load_questions()).classify(question, {})
    assert result.faq_title == title
    assert not result.additional_faq_titles and not result.needs_confirmation


def test_vectors_can_retrieve_without_keywords_and_reject_near_ties(monkeypatch):
    encoder = Mock()
    encoder.encode.return_value = [[1.0, 0.0]]
    titles = list(hybrid_search._catalog())
    rows = [[0.0, 1.0] for _ in range(len(titles) * 2)]
    rows[titles.index(FLEXIBLE)] = [1.0, 0.0]
    monkeypatch.setattr(hybrid_search, "_index", lambda model: (encoder, rows))
    language = CustomerLanguage(OfflineSalesModel(), load_questions())
    question = "我的空闲每天都不同，也能参加么？"
    assert not hybrid_search.topics(question)
    assert language.classify(question, {}).faq_title == FLEXIBLE
    rows[titles.index(BEGINNER)] = [1.0, 0.0]
    assert language.classify(question, {}).notice == UNSUPPORTED
    encoder.encode.side_effect = RuntimeError("encoder offline")
    assert language.classify("公司报销需要票据，能开么？", {}).faq_title == INVOICE


@pytest.mark.parametrize(("question", "expected"), [
    ("能给我开张发票么", INVOICE),
    ("单位让我拿张报销用的票据，你们能出吗？", INVOICE),
    ("我一直上夜班，白天才有空听课，可以参加吗？", FLEXIBLE),
    ("上班排班每周都变，我只能挑休息日听课，跟得上吗？", FLEXIBLE),
    ("我完全没写过代码，也能跟得上吗？", BEGINNER),
    ("我不想问学费，只想问能不能开发票", INVOICE),
    ("我经常加班，没有大段空闲也可以上课吗？", FLEXIBLE),
    ("录播课要按每周总时间规划，还是必须每天打卡？", "看课时间和作业时间能分开安排吗？"),
    ("每天啥时候有人解答学习问题？", "老师几点在线？辅导时间是几点到几点？"),
    ("下单之后我该怎么申请发票？", INVOICE),
    ("我还没报名，想问报名之后能不能开发票？", INVOICE),
])
def test_novel_wording(question, expected):
    decision = CustomerLanguage(OfflineSalesModel(), load_questions()).classify(question, {})
    assert decision.faq_title == expected


@pytest.mark.parametrize(("question", "title"), [
    ("没授权登记这个号码，能继续问一下课程吗？", "游客能先咨询吗？"),
    ("不想继续跟进了，哪个渠道能撤回联系授权？", "不想再被联系时，怎么撤回跟进意愿？"),
])
def test_declining_contact_keeps_the_question_about_consent(question, title):
    language = CustomerLanguage(OfflineSalesModel(), load_questions())
    assert language.classify(question, {}).faq_title == title


@pytest.mark.parametrize("question", [
    "课程有效期 12 个月是什么意思？服务多久？", "课程有效期十二个月到期了还能看吗？",
    "付完款还能补开发票吗", "可以开增值税专用发票吗？", "你们能给我开张专票吗？",
    "这周日晚上十点一定有老师帮我改作业吗？", "我不需要开发票", "不是想问学费多少钱",
    "发票多久能开好？", "不买课能开票吗？", "能不能先开张发票，之后再付款？",
    "发票抬头可以改成公司的吗？", "发票长什么样？", "课程服务期两年半是吗？",
    "上课要强制每天准时打卡吗？", "报名后能把住宿费也开到发票里吗？",
])
def test_no_assumptions_when_conditions_change(question):
    decision = CustomerLanguage(OfflineSalesModel(), load_questions()).classify(question, {})
    assert decision.faq_title is None and "工作人员" in decision.notice


def test_several_questions_keep_order_and_partial_confirmation():
    language = CustomerLanguage(OfflineSalesModel(), load_questions())
    result = language.classify("零基础能学吗？学费多少钱？", {})
    assert (result.faq_title, result.additional_faq_titles) == (BEGINNER, (PRICE,))
    result = language.classify("能开发票吗？住宿能带宠物吗？", {})
    assert result.faq_title == INVOICE and result.needs_confirmation
    result = language.classify("我想了解的是零基础能学吗，收费标准是多少，能开票吗", {})
    assert (result.faq_title, *result.additional_faq_titles) == (BEGINNER, PRICE, INVOICE)
    assert not result.needs_confirmation
    result = language.classify("课程多久能学完？能开发票吗？", {})
    assert result.faq_title == "课程一般几个月能学完？学习周期多久？"
    assert result.additional_faq_titles == (INVOICE,)


def test_deepseek_must_select_from_five_candidates():
    llm = FakeLLMAdapter(responses=[json.dumps({"route": "学完能帮我解决毕业设计吗？"})])
    language = CustomerLanguage(llm, load_questions(), model_routing=True)
    result = language.classify("财务报销要发票，能帮我办吗？", {})
    items = json.loads(llm.calls[0]["messages"][-1]["content"])["资料"]
    assert 1 <= len(items) <= 5 and INVOICE in [entry["标题"] for entry in items]
    assert result.notice == UNSUPPORTED


def test_model_only_sees_five_redacted_candidates_and_cannot_expand_them():
    kb = Mock()
    kb.search.return_value = [
        {"score": 0.95 - i * 0.02, "text": f"校区寄存柜请在第{i + 1}个窗口办理。",
         "metadata": {"title": f"校区寄存柜 {i}", "documentId": f"internal_id_{i}"}}
        for i in range(8)
    ]
    model = FakeLLMAdapter(responses=['{"route":[1]}', '{"route":[6]}'])
    language = CustomerLanguage(model, load_questions(), model_routing=True, kb=KbAnswers(kb, top_k=8))
    question = "校区寄存柜如何办理？微信号 demo_private"
    decision = language.classify(question, {})
    assert decision.kb_answers[0].source_ref["documentId"] == "internal_id_0"
    prompt = model.last_messages[-1]["content"]
    assert len(json.loads(prompt)["资料"]) == 5 and "internal_id" not in prompt
    assert "demo_private" not in prompt and "demo_private" not in kb.search.call_args.args[0]
    assert language.classify(question, {}).notice == UNSUPPORTED
    assert language.classify("课程有效期12个月到期了怎么办？", {}).notice == UNSUPPORTED
    assert model.call_count == 2


def test_api_queries_sales_kb_for_unknown_question_only(sales_db, app_factory, monkeypatch):
    retrieval = Mock()
    retrieval.search.return_value = [{
        "score": 0.92, "text": "根据资料说，校区寄存柜可在前台预约。",
        "metadata": {"documentId": "kbd_test", "headingPath": "接待", "title": "校区寄存柜"},
    }]
    monkeypatch.setattr("contexts.sales_assistant.interface.dependencies.get_kb_retrieval", lambda: retrieval)
    with TestClient(app_factory()) as client:
        def ask(message):
            return client.post("/api/v1/sales/chat", json={
                "conversationId": f"conv_{uuid4().hex[:12]}", "message": message,
            }).json()["data"]

        assert ask(INVOICE)["reply"] == FaqAnswers.local().answer(INVOICE)
        retrieval.search.assert_not_called()
        result = ask("校区寄存柜如何预约？")
        assert result["reply"] == "校区寄存柜可在前台预约。"
        retrieval.search.assert_called_once()
        assert retrieval.search.call_args.kwargs["collection"] == "sales_kb"
        assert ask("今天股市行情怎么样？")["reply"] == UNSUPPORTED
    with Session(sales_db) as session:
        message = session.scalars(select(SalesMessage).where(
            SalesMessage.conversation_id == result["sessionId"], SalesMessage.role == "assistant",
        )).one()
        assert message.sources[0]["documentId"] == "kbd_test"
