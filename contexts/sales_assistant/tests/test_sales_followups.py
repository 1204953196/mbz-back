"""通过正式路由核对选课、非标准问法和跨轮授权，两个入口共用同一组断言。"""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from scripts.seed_data import seed
from shared.infrastructure.db.models import Lead

CONSENT = "我同意老师联系我，微信号：qa_student_03。"


@pytest.fixture
def ask(sales_db, app_factory):
    with Session(sales_db) as session:
        seed(session)
    with TestClient(app_factory()) as client:
        conversations = {}

        def send(message, visitor="first"):
            cid = conversations.setdefault(visitor, f"conv_{uuid4().hex[:12]}")
            response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})
            assert response.status_code == 200
            data = response.json()["data"]
            assert data["sessionId"] == cid
            return data

        yield send


def test_invitation_only_for_confirmed_missing_course(ask, sales_db):
    for question in ("我想学量子物理，能给我推荐量子力学课程吗？", "《量子力学》这门课讲什么？",
                     "请查一下 Rust 相关课程"):
        result = ask(question)
        assert not result["courses"] and not result["leadCaptured"]
        assert "联系方式" in result["reply"] and "没有" in result["reply"]
    assert "联系方式" not in ask("人工智能")["reply"]
    with Session(sales_db) as db:
        assert db.scalar(select(Lead)) is None


def test_intro_without_a_name_clarifies_then_follows_the_selected_course(ask):
    for text in ("课程简介", "我想看一下课程简介", "能介绍一下这门课吗？"):
        prompt = ask(text)
        assert "课程名" in prompt["reply"] and "联系" not in prompt["reply"]
        assert not prompt["courses"] and not prompt["leadCaptured"]
    known = ask("知识图谱")
    assert "杏林知识图谱" in known["reply"] and len(known["courses"]) == 1
    assert ask("课程简介")["reply"] == known["reply"]
    assert ask("课程介绍是什么？")["reply"] == known["reply"]


def test_asking_which_courses_exist_is_a_catalog_request(ask):
    for question in ("课程有哪些？", "能给我介绍一下你们有哪些课程吗？"):
        overview = ask(question)
        assert "人工智能" in overview["reply"] and "后端开发" in overview["reply"]
        assert not overview["courses"]
    assert "大模型算法开发岗" in ask("介绍一下人工智能方向的课程")["reply"]
    assert "JavaSE 第一部分" in ask("介绍下Java基础的课程")["reply"]


def test_recommend_from_category_to_position_then_change_direction(ask):
    menu = ask("帮我推荐几门课程")
    assert not menu["courses"] and "本地演示" not in menu["reply"]
    assert menu["reply"].splitlines()[1:] == ["- 人工智能", "- 前端开发", "- 后端开发", "- 数据库开发"]
    for question in ("我想学人工智能，有哪些方向？", "推荐一下人工智能的课程", "AI有哪些课程推荐？"):
        ai = ask(question)
        assert ai["subject"]["subjectName"] == "人工智能"
        assert not ai["courses"] and not ai["subSubject"]
        assert ai["reply"].splitlines()[1:] == [
            "- 大模型应用开发岗", "- 大模型算法开发岗", "- 大模型公共知识",
        ]
    for question in ("我选大模型算法开发岗", "我想学大模型算法开发岗，有什么课推荐？", "算法岗"):
        result = ask(question)
        assert result["subSubject"]["subSubjectId"] == "2114657205011783682"
        assert {card["courseName"] for card in result["courses"]} == {
            "第五模块: Transformer热身赛", "第八模块：国产大模型算力架构设计",
            "第十模块：大模型微调技术", "大模型工程化落地算法引擎",
        }
        assert "4 门" in result["reply"] and "Transformer热身赛" in result["reply"]
    assert ask("人工智能")["subSubject"] is None
    empty = ask("大模型公共知识")
    assert not empty["courses"] and "没有匹配" in empty["reply"] and "大模型应用开发岗" in empty["reply"]
    assert [c["courseName"] for c in ask("大模型应用开发岗")["courses"]] == ["第九模块：杏林知识图谱"]
    assert ask("换个分类")["subject"] is None
    assert len(ask("数据库与JDBC")["courses"]) == 2


def test_named_position_without_prior_choice_and_course_followup(ask):
    result = ask("人工智能的大模型算法开发岗有哪些课程？")
    assert result["subject"]["subjectName"] == "人工智能" and len(result["courses"]) == 4
    details = ask("请介绍一下《第五模块: Transformer热身赛》")
    assert len(details["courses"]) == 1 and "88 分钟" in ask("这门课多久？")["reply"]
    assert "开票" in ask("可以开发票吗？")["reply"]


def test_typing_a_course_title_keeps_detail_context_without_selecting_a_job(ask, sales_db):
    first = ask("  transformer 热身赛？")
    assert "入门启蒙" in first["reply"]
    assert "入门启蒙" not in first["courses"][0]["intro"]
    assert "88 分钟" in ask("这门课多久？")["reply"]
    assert ask("这门课的简介是什么？")["reply"] == first["reply"]
    result = ask(CONSENT)
    with Session(sales_db) as db:
        row = db.get(Lead, result["leadId"])
        assert (row.intent_subject, row.intent_position) == (None, None)


def test_short_titles_and_ambiguous_technology_names(ask):
    assert "LoRA" in ask("大模型微调技术")["reply"]
    assert "LoRA" in ask("第十模块: 大模型微调技术")["reply"]
    assert "LoRA" in ask("第十模块: 大模型微调技术的课程简介是什么？")["reply"]
    assert "杏林知识图谱" in ask("杏林知识图谱")["reply"]
    assert "银行排队" in ask("C++银行排队项目")["reply"]
    ambiguous = ask("Spring Boot")
    assert not ambiguous["courses"]
    assert "SpringBoot精讲" in ambiguous["reply"] and "SpringBoot实战" in ambiguous["reply"]
    assert "物业管理" in ask("SpringBoot实战项目")["reply"]
    assert "物业管理" in ask("spring boot 实战项目(物业管理系统)")["reply"]
    java = ask("Java课程简介")
    assert "JavaSE" in java["reply"] and "JavaScript" not in java["reply"]
    assert len(ask("Go 后端")["courses"]) == 2
    assert "开票" in ask("可以开发票吗？")["reply"]


def test_typing_a_topic_with_or_without_the_word_course(ask):
    multiple = ask("大模型")
    assert "大模型微调技术" in multiple["reply"] and "大模型工程化" in multiple["reply"]
    assert multiple["intent"] == "course_intro" and not multiple["courses"]
    assert "LoRA" in ask("我想了解大模型微调技术课程")["reply"]
    assert "AI全栈班" in ask("AI")["reply"]
    assert "SpringBoot实战" in ask("物业管理系统")["reply"]
    java = ask("Java课程")
    assert "JavaSE" in java["reply"] and "JavaScript" not in java["reply"]
    for text in ("Python", "请介绍一下Python课程"):
        missing = ask(text, text)
        assert "没有找到" in missing["reply"] and "Python" in missing["reply"]
        assert missing["intent"] == "course_intro" and not missing["courses"] and not missing["leadCaptured"]


@pytest.mark.parametrize("model_routing", [False, True])
def test_self_study_variants_and_undecided_visitors(model_routing):
    language = CustomerLanguage(OfflineSalesModel(), load_questions(), model_routing=model_routing)
    standard = language.classify("可以自学吗？", {})
    assert standard.faq_title
    for text in ("支持自学吗？", "请问你们的课程支持自学吗", "能不能自学", "我可以自己学吗？"):
        assert language.classify(text, {}) == standard
    for text in ("我是小白，不知道怎么选课", "不清楚该怎么选方向", "还是不知道怎么选，能让老师帮我看看吗？"):
        decision = language.classify(text, {})
        assert decision.intent == "direction_guide" and decision.uncertain


def test_faq_and_clarification_stay_separate(ask):
    assert ask("支持自学吗？")["reply"] == FaqAnswers.local().answer("这跟自学一样啊，都是自己看视频？")
    first = ask("我是小白，不知道怎么选课")
    assert "人工智能" in first["reply"] and not first["courses"]
    assert "老师" in ask("还是不知道怎么选，能让老师帮我看看吗？")["reply"]
    assert "联系方式" not in ask("有哪些课程？")["reply"]
    assert "开票" in ask("可以开发票吗？")["reply"]


def test_short_course_requests_keep_the_stated_goal(ask):
    python = ask("我想学Python，有什么推荐？")
    assert python["intent"] in {"direction_guide", "course_intro"}
    assert "方向" in python["reply"] or python["courses"]
    go = ask("想学 Go 后端，零基础", "go")
    assert [c["courseName"] for c in go["courses"]] == ["Go 后端开发实战"]
    for followup in ("这个课多久？", "这节课多长时间？"):
        assert "96 分钟" in ask(followup, "go")["reply"]


def test_goal_with_separately_listed_skills_still_requires_direction(ask):
    first = ask("想学日期选择控件，有什么课推荐？")
    assert "JavaScript" in first["reply"] and not first["courses"]
    selected = ask("JavaScript")
    assert "JavaScript其他框架" in [c["courseName"] for c in selected["courses"][:3]]


def test_viewing_a_course_then_choosing_only_its_parent_does_not_select_a_job(ask, sales_db):
    ask("《第五模块: Transformer热身赛》这门课讲什么？")
    options = ask("人工智能")
    assert not options["courses"] and "大模型应用开发岗" in options["reply"]
    result = ask(CONSENT)
    with Session(sales_db) as db:
        row = db.get(Lead, result["leadId"])
        assert (row.intent_subject, row.intent_position) == ("人工智能", None)


def test_undecided_visitor_does_not_inherit_a_stale_position(ask, sales_db):
    ask("大模型应用开发岗")
    ask("我还是不知道怎么选课")
    result = ask(CONSENT)
    with Session(sales_db) as db:
        row = db.get(Lead, result["leadId"])
        assert (row.intent_subject, row.intent_position) == (None, None)


def test_confirmed_direction_persists_through_faq_and_retry(ask, sales_db):
    ask("人工智能")
    assert ask("大模型应用开发岗")["courses"]
    ask("可以开发票吗？")
    assert not ask("不同意留资，微信号：qa_student_03。")["leadCaptured"]
    first = ask(CONSENT)
    assert first["leadCaptured"] and ask(CONSENT)["leadId"] == first["leadId"]
    with Session(sales_db) as db:
        row = db.scalars(select(Lead)).one()
        assert (row.intent_subject, row.intent_position) == ("人工智能", "大模型应用开发岗")
        assert row.vip_reported


def test_changed_direction_and_other_visitor_do_not_mix(ask, sales_db):
    ask("大模型应用开发岗")
    ask("改选后端开发")
    ask("Java基础")
    first = ask("我不能接电话，不过我允许工作人员通过我的微信号 qa_test_123 联系我。")
    second = ask(CONSENT, "other")
    with Session(sales_db) as db:
        row = db.get(Lead, first["leadId"])
        assert (row.intent_subject, row.intent_position) == ("后端开发", None)
        other = db.get(Lead, second["leadId"])
        assert (other.intent_subject, other.intent_position) == (None, None)


def test_new_explicit_intent_supersedes_previous_and_lookup_is_not_selection(ask, sales_db):
    ask("大模型应用开发岗")
    current = ask("我同意老师联系我，电话：13800008000，想学后端开发。")
    ask("《第五模块: Transformer热身赛》这门课讲什么？", "other")
    other = ask(CONSENT, "other")
    with Session(sales_db) as db:
        row = db.get(Lead, current["leadId"])
        assert (row.intent_subject, row.intent_position) == ("后端开发", None)
        viewed = db.get(Lead, other["leadId"])
        assert (viewed.intent_subject, viewed.intent_position) == (None, None)
