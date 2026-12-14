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
