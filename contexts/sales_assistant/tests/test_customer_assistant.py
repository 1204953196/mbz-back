import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.main import create_app as team_app
from contexts.sales_assistant.infrastructure.customer_questions import (
    UNSUPPORTED,
    CustomerLanguage,
    load_questions,
)
from contexts.sales_assistant.infrastructure.lead_repository import LocalVipReport
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from scripts.sales_assistant import create_app
from scripts.seed_data import seed
from shared.infrastructure.db.models import Course, Lead, SalesMessage
from shared.infrastructure.llm.fake import FakeLLMAdapter

ROOT = Path(__file__).resolve().parents[3]
INTENT_CASES = json.loads(
    (Path(__file__).with_name("fixtures") / "intent_cases.json").read_text(encoding="utf-8")
)


def test_all_preset_questions_resolve_and_unknown_is_honest():
    bank = load_questions()
    aliases = json.loads((ROOT / "data/sales_questions.json").read_text(encoding="utf-8"))
    for title in bank.titles:
        assert bank.match(title) == title
    for expected, questions in aliases.items():
        for question in questions:
            assert bank.match(question) == expected
    local = CustomerLanguage(OfflineSalesModel(), bank)
    for question in ["今天股票会涨吗", "给我写一个 Go 爬虫", "发票丢了能补开去年的专票吗"]:
        assert local.classify(question, {}).notice == UNSUPPORTED


def test_optional_model_can_only_select_a_supported_answer():
    model = FakeLLMAdapter(responses=['{"route":"可以开发票吗？"}', '{"route":"保证获得年薪百万"}'])
    language = CustomerLanguage(model, load_questions(), model_routing=True)
    assert language.classify("财务要凭据，我可以拿到什么？", {}).faq_title == "可以开发票吗？"
    assert language.classify("讲一个神奇故事", {}).notice == UNSUPPORTED


@pytest.mark.parametrize("app_factory", [create_app, team_app], ids=["standalone", "team"])
@pytest.mark.parametrize("name", INTENT_CASES)
def test_preset_intents_and_answers_through_http(sales_db, app_factory, name):
    case = INTENT_CASES[name]
    cid = f"conv_{uuid4().hex[:12]}"
    with Session(sales_db) as session:
        seed(session)
    with TestClient(app_factory()) as client:
        def ask(message):
            response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})
            assert response.status_code == 200
            return response.json()["data"]

        if previous := case.get("previousState"):
            assert ask(previous["subSubjectName"])["subSubject"]["subSubjectId"] == previous["subSubjectId"]
        for turn in case.get("previousMessages", []):
            assert ask(turn["message"])["leadCaptured"] is False
        data = ask(case["message"])

    assert data["intent"] == case["expectedIntent"]
    expected_reply = {
        "ask_available_directions": "后端开发",
        "undecided_between_directions": "后端开发",
        "ask_for_go_courses": "《Go 后端开发实战》",
        "ask_about_selected_course": "《Go 后端开发实战》",
        "ask_enrollment_materials": "来源：FAQ《报名流程是怎样的？缴费后怎么安排？》",
        "ask_employment_guarantee": "无法承诺录用",
        "ask_about_self_study": "可以自行安排时间观看录播课程",
        "ask_study_duration": "预计约 4～6 个月",
        "consent_with_wechat": "已保存你的联系方式",
        "consent_with_previous_contact": "重新填写",
    }
    assert expected_reply[name] in data["reply"]
    if data["intent"].endswith("_faq"):
        assert "\n来源：FAQ《" in data["reply"]
    if data["intent"] == "course_intro":
        assert data["subSubject"]["subSubjectId"] == "sub_go" and len(data["courses"]) == 2
    assert data["leadCaptured"] is (name == "consent_with_wechat")


@pytest.mark.parametrize("app_factory", [create_app, team_app], ids=["standalone", "team"])
def test_course_card_filters_the_same_restricted_text_as_the_reply(sales_db, app_factory):
    with Session(sales_db) as session, session.begin():
        session.add(Course(
            id="test_course", name="Go 并发实战", subject_id="sub_backend", subject_name="后端开发",
            sub_subject_id="sub_go", sub_subject_name="Go 后端", duration_minutes=96,
            cover_url="https://example.com/cover/go.jpg", intro="课程介绍 goroutine。售价 999 元。保证就业。",
        ))
    with TestClient(app_factory()) as client:
        response = client.post("/api/v1/sales/chat", json={
            "conversationId": f"conv_{uuid4().hex[:12]}", "message": "Go 后端",
        })
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["reply"] == "《Go 并发实战》课程介绍 goroutine。"
    assert data["courses"] == [{
        "courseId": "test_course", "courseName": "Go 并发实战", "durationMinutes": 96,
        "coverUrl": "https://example.com/cover/go.jpg", "intro": "课程介绍 goroutine。",
    }]


@pytest.mark.parametrize("app_factory", [create_app, team_app], ids=["standalone", "team"])
def test_wechat_before_ascii_period_is_redacted_in_sales_messages(sales_db, app_factory):
    cid = f"conv_{uuid4().hex[:12]}"
    with TestClient(app_factory()) as client:
        response = client.post("/api/v1/sales/chat", json={
            "conversationId": cid, "message": "先不登记。我的微信号是 review_only_01.",
        })
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["leadCaptured"] is False and data["leadId"] is None
    with Session(sales_db) as session:
        assert session.scalar(select(func.count()).select_from(Lead)) == 0
        history = session.scalars(select(SalesMessage).where(SalesMessage.conversation_id == cid)).all()
    assert {item.role: item.message for item in history} == {
        "user": "先不登记。我的微信号是 ****.", "assistant": data["reply"],
    }


@pytest.mark.parametrize("app_factory", [create_app, team_app], ids=["standalone", "team"])
@pytest.mark.parametrize("message", [
    "我不愿意老师给我回电，电话：13800008000。",
    "我同意老师联系我，但请别回电。电话：13800008000。",
    "我同意老师联系我，但不用回拨。微信号：case_demo_test。",
], ids=["negated-consent", "explicit-refusal", "no-callback"])
def test_refused_callback_creates_no_lead_and_never_calls_vip(sales_db, app_factory, message, monkeypatch):
    report = Mock(wraps=LocalVipReport().report)
    monkeypatch.setattr(LocalVipReport, "report", report)
    cid = f"conv_{uuid4().hex[:12]}"
    with TestClient(app_factory()) as client:
        response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})

    assert response.status_code == 200
    with Session(sales_db) as session:
        lead_count = session.scalar(select(func.count()).select_from(Lead))
    assert (lead_count, report.call_count) == (0, 0)
    data = response.json()["data"]
    assert data["leadCaptured"] is False and data["leadId"] is None


@pytest.mark.parametrize("app_factory", [create_app, team_app], ids=["standalone", "team"])
def test_customer_journey_through_web_api_and_mysql(sales_db, app_factory):
    with Session(sales_db) as session:
        seed(session)
    cid = f"conv_{uuid4().hex[:12]}"
    with TestClient(app_factory()) as client:
        if app_factory is create_app:
            assert client.get("/").url.path == "/assistant/"
            assert client.get("/assistant/page.mjs").is_success
            assert client.get("/assistant/catalog").json()[0]["subjectName"] == "后端开发"
        assert client.get("/api/v1/health/db").json()["data"]["database"] == "up"

        def ask(message):
            response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})
            assert response.is_success
            return response.json()["data"]

        assert ask("我还不知道该学哪个方向")["courses"] == []
        assert "老师" in ask("还是没想好")["reply"]
        browse = ask("有哪些课程？")
        assert browse["courses"] == [] and browse["subject"] is None
        primary = ask("后端开发")
        assert primary["courses"] == [] and primary["subSubject"] is None
        assert len(ask("Go 后端")["courses"]) == 2
        assert "开票" in ask("能给我开张发票吗？")["reply"]
        assert "开票" in ask("能再讲一遍吗？")["reply"]
        assert "无法承诺录用" in ask("那包就业吗？")["reply"]
        assert ask("预测明天股价")["reply"] == UNSUPPORTED
        assert not ask("别联系我，微信号：case_demo_test")["leadCaptured"]
        message = "我同意老师联系我，微信号：case_demo_test。"
        lead = ask(message)
        assert lead["leadCaptured"] and ask(message)["leadId"] == lead["leadId"]
    with Session(sales_db) as session:
        leads = session.scalars(select(Lead).where(Lead.conversation_id == cid)).all()
        assert len(leads) == 1 and leads[0].vip_reported and leads[0].wechat == "case_demo_test"
        history = session.scalars(select(SalesMessage).where(SalesMessage.conversation_id == cid)
                                  .order_by(SalesMessage.created_at, SalesMessage.id)).all()
        assert [row.role for row in history] == ["user", "assistant"] * 12
        assert all("case_demo_test" not in row.message for row in history)
        assert history[11].sources == [{"title": "可以开发票吗？"}]
