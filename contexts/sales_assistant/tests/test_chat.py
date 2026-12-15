"""D3 假端口联测，复用 D1 的十条意图 fixture。"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from contexts.sales_assistant.application.chat import ChatTurn, SalesChat
from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.domain.course_details import course_consultation
from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.memory.in_memory import InMemoryStore

FIXTURES = Path(__file__).with_name("fixtures")
INTENTS = json.loads((FIXTURES / "intent_cases.json").read_text(encoding="utf-8"))
EXAMPLES = json.loads((FIXTURES / "chat_cases.json").read_text(encoding="utf-8"))
GO_CARDS = EXAMPLES["course_recommendation"]["response"]["data"]["courses"]
CONV = "conv_a1b2c3d4e5f6"
KEY = f"sales:{CONV}"
STUDENT_FAQ = json.loads((FIXTURES / "student_faq_cases.json").read_text(encoding="utf-8"))


@pytest.fixture
def rig():
    courses = Mock()
    courses.get_all_subject.return_value = [
        {"subjectId": "sub_backend", "subjectName": "后端开发", "children": [
            {"subSubjectId": "sub_go", "subSubjectName": "Go 后端"}]},
        {"subjectId": "sub_front", "subjectName": "前端开发", "children": [
            {"subSubjectId": "sub_vue", "subSubjectName": "Vue 前端"}]},
    ]
    courses.get_front_course_list.return_value = GO_CARDS[:1]
    llm = FakeLLMAdapter(default_response='{"intent":"direction_guide"}')
    memory = InMemoryStore()
    faq = Mock(return_value=FaqAnswer("FAQ 测试答复"))
    capture = Mock(return_value=("已登记", "lead_123456789abc"))
    save = Mock()
    chat = SalesChat(SalesLanguage(llm), courses, memory, faq=faq, capture=capture, save_turn=save)
    return chat, memory, courses, llm, faq, capture, save


@pytest.mark.parametrize("case", INTENTS.values(), ids=INTENTS)
def test_d1_intents_route_and_save_one_exchange(rig, case):
    chat, memory, courses, llm, faq, capture, save = rig
    if "previousState" in case:
        memory.set(KEY, case["previousState"], 1800)
    intent = case["expectedIntent"]
    llm.set_responses([json.dumps({"intent": intent}), '{"reply":"《虚构课程》"}'])
    turn = ChatTurn(CONV, case["message"])
    result = chat.chat(turn)
    assert result.intent == intent
    assert result.session_id == CONV
    save.assert_called_once_with(turn, result.reply, result.faq_title)
    if intent.endswith("_faq"):
        faq.assert_called_once()
        assert result.reply == faq.return_value.reply
    elif intent == "lead_capture":
        capture.assert_called_once()
        assert result.lead_id == capture.return_value[1]
        assert memory.get(KEY)["stage"] == "captured"
    if intent.endswith("_faq") or intent == "lead_capture":
        courses.get_all_subject.assert_not_called()
    elif intent == "course_intro":
        courses.get_front_course_list.assert_called_once_with("sub_backend", "sub_go")
        assert result.courses == GO_CARDS[:1]
        assert "虚构" not in result.reply


def test_sequence_switch_and_expiry(rig, monkeypatch):
    chat, memory, courses, llm, *_ = rig
    now = [1000.]
    from shared.infrastructure.memory import in_memory
    monkeypatch.setattr(in_memory, "time", Mock(monotonic=lambda: now[0]))
    assert "后端开发" in chat.chat(ChatTurn(CONV, "想学编程")).reply
    assert "Go 后端" in chat.chat(ChatTurn(CONV, "后端开发")).reply
    courses.get_front_course_list.assert_not_called()
    llm.set_responses(['{"intent":"course_intro"}', '{"reply":"《别的课程》"}'])
    result = chat.chat(ChatTurn(CONV, "Go 后端"))
    assert result.courses[0]["durationMinutes"] == 96
    assert GO_CARDS[0]["courseName"] in result.reply
    assert memory.get(KEY) == {
        "subjectId": "sub_backend", "subjectName": "后端开发", "subSubjectId": "sub_go",
        "subSubjectName": "Go 后端", "intent": "course_intro", "stage": "recommended",
        "selectionConfirmed": True,
        "lastReply": result.reply, "lastCourseName": GO_CARDS[0]["courseName"],
    }
    switched = chat.chat(ChatTurn(CONV, "改选前端开发", subject_id="sub_backend", sub_subject_id="sub_go"))
    assert switched.courses == [] and "Vue 前端" in switched.reply
    assert memory.get(KEY)["subSubjectId"] is None
    assert memory.get(KEY)["subjectId"] == "sub_front"
    now[0] += 1799
    assert memory.get(KEY) is not None
    now[0] += 1
    restarted = chat.chat(ChatTurn(CONV, "这个方向呢？"))
    assert restarted.state.subject_id is None and "后端开发" in restarted.reply
    courses.get_front_course_list.assert_called_once_with("sub_backend", "sub_go")


def test_uncertainty_first_clarifies_then_invites_advisor(rig):
    chat, _, courses, llm, *_ = rig
    llm.set_responses(['{"intent":"direction_guide","uncertain":true}'] * 2)
    assert "后端开发" in chat.chat(ChatTurn(CONV, "我没想好方向")).reply
    assert "老师" in chat.chat(ChatTurn(CONV, "还是不确定")).reply
    courses.get_front_course_list.assert_not_called()


@pytest.mark.parametrize("bad", ["not JSON", '{"other":"没有 reply"}'])
def test_bad_recommendation_retries_once_then_uses_only_course_facts(rig, bad):
    chat, _, _, llm, *_ = rig
    llm.set_responses(['{"intent":"course_intro"}', bad, bad])
    result = chat.chat(ChatTurn(CONV, "课程介绍", subject_id="sub_backend", sub_subject_id="sub_go"))
    assert result.courses == GO_CARDS[:1]
    assert GO_CARDS[0]["courseName"] in result.reply
    assert llm.call_count == 3


def test_empty_list_and_service_failure_are_distinct(rig):
    chat, memory, courses, llm, *_ = rig
    turn = ChatTurn(CONV, "Go 后端")
    courses.get_front_course_list.return_value = []
    empty = chat.chat(turn)
    assert empty.courses == [] and "没有匹配" in empty.reply and "联系方式" in empty.reply
    courses.get_front_course_list.side_effect = InternalErrorException()
    failed = chat.chat(turn)
    assert "重试" in failed.reply and "没有匹配" not in failed.reply
    assert memory.get(KEY)["stage"] == "classifying"


def test_bad_intent_and_failed_persistence(rig):
    chat, memory, courses, llm, _, _, save = rig
    llm.set_responses(['{"intent":"unexpected"}'])
    result = chat.chat(ChatTurn(CONV, "你好"))
    assert result.intent == "direction_guide"
    save.side_effect = RuntimeError("storage failed")
    with pytest.raises(RuntimeError, match="storage failed"):
        chat.chat(ChatTurn("conv_123456789abc", "后端开发"))
    assert memory.get("sales:conv_123456789abc") is None


def test_recommendation_can_select_a_grounded_sentence_without_changing_cards(rig):
    chat, _, courses, llm, *_ = rig
    courses.get_front_course_list.return_value = GO_CARDS
    second = GO_CARDS[1]
    sentence = f"《{second['courseName']}》{second['intro']}"
    llm.set_responses(['{"intent":"course_intro"}', json.dumps({"reply": sentence})])
    result = chat.chat(ChatTurn(CONV, "介绍一下", subject_id="sub_backend", sub_subject_id="sub_go"))
    assert result.reply == sentence
    assert result.courses == GO_CARDS
    assert [call["temperature"] for call in llm.calls] == [0.0, 0.6]


def test_repeated_uncertainty_without_optional_model_flag(rig):
    chat, _, courses, *_ = rig
    assert "后端开发" in chat.chat(ChatTurn(CONV, "还没想好")).reply
    assert "老师" in chat.chat(ChatTurn(CONV, "还是没想好")).reply
    courses.get_front_course_list.assert_not_called()


def test_explicit_primary_disambiguates_a_shared_secondary_name(rig):
    chat, _, courses, *_ = rig
    tree = courses.get_all_subject.return_value
    tree[0]["children"].append({"subSubjectId": "sub_api_b", "subSubjectName": "接口设计"})
    tree[1]["children"].append({"subSubjectId": "sub_api_f", "subSubjectName": "接口设计"})
    chat.chat(ChatTurn(CONV, "后端开发"))
    chat.chat(ChatTurn(CONV, "接口设计"))
    courses.get_front_course_list.assert_called_once_with("sub_backend", "sub_api_b")


def test_save_port_receives_the_question_and_answer_with_visitor_identity(rig):
    chat, memory, _, llm, _, capture, save = rig
    turn = ChatTurn(CONV, "请问开发票吗？", user_id="stu_123")
    llm.set_responses(['{"intent":"enrollment_faq"}', '{"intent":"lead_capture"}'])
    answer = chat.chat(turn)
    save.assert_called_once_with(turn, answer.reply, answer.faq_title)
    capture.return_value = ("请先确认联系方式。", None)
    result = chat.chat(ChatTurn(CONV, "请联系我", user_id=turn.user_id))
    assert result.lead_id is None and memory.get(KEY)["stage"] != "captured"


@pytest.mark.parametrize("case", STUDENT_FAQ, ids=[case["sourceTitle"] for case in STUDENT_FAQ])
def test_student_faq_routes_with_a_real_source_after_course_selection(rig, case):
    _, memory, courses, llm, _, capture, save = rig
    faq = Mock(wraps=FaqAnswers.local().resolve)
    language = CustomerLanguage(llm, load_questions(), courses=courses)
    chat = SalesChat(language, courses, memory, faq=faq, capture=capture, save_turn=save)
    memory.set(KEY, INTENTS["ask_about_selected_course"]["previousState"], 1800)
    result = chat.chat(ChatTurn(CONV, case["message"]))
    assert (result.intent, result.faq_title) == (case["expectedIntent"], case["sourceTitle"])
    assert case["expectedFact"] in result.reply and "来源" not in result.reply
    save.assert_called_once_with(ChatTurn(CONV, case["message"]), result.reply, case["sourceTitle"])
    assert result.state.sub_subject_id == "sub_go"
    faq.assert_called_once()
    capture.assert_not_called()
    courses.get_front_course_list.assert_not_called()


def test_comparing_career_directions_after_recommendation_is_not_a_new_selection(rig):
    chat, memory, courses, llm, faq, *_ = rig
    memory.set(KEY, INTENTS["ask_about_selected_course"]["previousState"], 1800)
    llm.set_responses(['{"intent":"direction_guide","compareDirections":true}'])
    turn = ChatTurn(
        CONV, "前端和后端是什么？我应该选哪个岗位？",
        subject_id="sub_backend", sub_subject_id="sub_go",
    )
    faq.return_value = FaqAnswer("前端展示商品，后端处理订单。", turn.message)
    result = chat.chat(turn)
    assert result.intent == "direction_guide" and result.courses == []
    assert "前端开发" in result.reply and "后端开发" in result.reply
    assert result.state.sub_subject_id == "sub_go"
    assert result.reply.endswith(faq.return_value.reply)
    faq.assert_called_once_with(turn, result.state)
    courses.get_front_course_list.assert_not_called()


def test_named_course_questions_keep_catalog_and_verified_enrollment_answer(rig):
    _, memory, courses, llm, _, capture, save = rig
    courses.get_front_course_list.side_effect = lambda parent, _: [{
        "courseId": "java2", "courseName": "JavaSE 第二部分",
        "intro": "课程讲解封装与方法重载。保证月薪过万。",
    }] if parent == "sub_backend" else []
    faq = FaqAnswers.local()
    language = CustomerLanguage(llm, load_questions(), courses=courses)
    chat = SalesChat(
        language, courses, memory, faq=faq.resolve, capture=capture, save_turn=save,
        course_intro=lambda *_: "课程讲解封装与方法重载。需要掌握 Java 基础语法。",
    )

    turn = ChatTurn(CONV, "请介绍一下《JavaSE 第二部分》的内容和报名方式。")
    result = chat.chat(turn)
    assert [card["courseId"] for card in result.courses] == ["java2"]
    assert "封装与方法重载" in result.reply and "月薪" not in result.reply
    assert result.faq_title == "报名流程是怎样的？缴费后怎么安排？"
    assert result.reply.endswith(faq.answer(result.faq_title))
    save.assert_called_once_with(turn, result.reply, result.faq_title)
    assert "封装与方法重载" in chat.chat(ChatTurn(CONV, "这门课讲什么？")).reply

    for message in ("我想了解《JavaSE 第二部分》，这门课适合什么基础的学员？",
                    "《JavaSE 第二部分》适合哪些人？怎么报名？"):
        answer = chat.chat(ChatTurn(CONV, message))
        assert "封装与方法重载" in answer.reply and "需要掌握 Java 基础语法" in answer.reply
        assert bool(answer.faq_title) == ("报名" in message)
    assert "封装与方法重载" in chat.chat(ChatTurn(CONV, "我想咨询《JavaSE 第二部分》")).reply
    unknown = chat.chat(ChatTurn(CONV, "请介绍一下《不存在的课程》的内容和报名方式。"))
    assert "没有找到" in unknown.reply and not unknown.courses and not unknown.faq_title
    capture.assert_not_called()


def test_combined_course_questions_preserve_contact_and_pricing_routes():
    assert course_consultation("请介绍一下JavaSE 第二部分的内容与报名流程", None) == (
        "JavaSE 第二部分", False, True,
    )
    assert course_consultation("这门课适合谁，如何报名？", "入门课") == ("入门课", True, True)
    for message in (
        "《入门课》的报名费多少钱？", "《入门课》能保证就业吗？",
        "我不同意联系我，怎么报名《入门课》？", "《入门课》如何报名？我同意老师联系我，电话：13800000000。",
    ):
        assert course_consultation(message, "入门课") is None
