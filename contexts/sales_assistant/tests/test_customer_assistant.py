import json
import socket
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure.customer_questions import (
    UNSUPPORTED,
    CustomerLanguage,
    load_questions,
)
from contexts.sales_assistant.infrastructure.lead_repository import LocalVipReport
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from scripts import sales_assistant
from scripts.sales_assistant import bind_web_port, create_app
from scripts.sales_local_mysql import local_mysql_home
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


def test_local_mysql_uses_profile_when_project_data_directory_is_read_only(tmp_path, monkeypatch):
    project = tmp_path / "repo"
    profile = tmp_path / "profile"
    monkeypatch.setenv("LOCALAPPDATA", str(profile))
    original_home = local_mysql_home(project)
    assert original_home == project / ".sales-local"

    def deny_write(*args, **kwargs):
        raise PermissionError("[WinError 5] 拒绝访问。")

    monkeypatch.setattr("scripts.sales_local_mysql.tempfile.TemporaryDirectory", deny_write)
    fallback = local_mysql_home(project)
    assert fallback.parent == profile / "mbz-sales"
    assert local_mysql_home(project) == fallback
    assert original_home.is_dir()


def test_web_port_falls_back_only_when_the_user_did_not_specify_one(monkeypatch):
    with socket.socket() as occupied, socket.socket() as automatic, socket.socket() as explicit:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        monkeypatch.setattr(sales_assistant, "_DEFAULT_PORT", port)
        fallback = bind_web_port(automatic, None)
        assert fallback != port and automatic.getsockname() == ("127.0.0.1", fallback)
        with pytest.raises(OSError):
            bind_web_port(explicit, port)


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
        "ask_enrollment_materials": "报到表、合同样本和收款说明",
        "ask_employment_guarantee": "无法承诺录用",
        "ask_about_self_study": "可以自行安排时间观看录播课程",
        "ask_study_duration": "预计 4～6 个月",
        "consent_with_wechat": "已登记您的联系方式",
        "consent_with_previous_contact": "重新填写",
    }
    assert expected_reply[name] in data["reply"]
    assert "来源" not in data["reply"]
    if data["intent"] == "course_intro":
        assert data["subSubject"]["subSubjectId"] == "sub_go" and len(data["courses"]) == 2
    assert data["leadCaptured"] is (name == "consent_with_wechat")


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
    assert "不会登记" in data["reply"]


def test_explicit_wechat_only_consent_and_platform_faq(sales_db, app_factory):
    conversation = f"conv_{uuid4().hex[:12]}"
    wechat = "review_example_01"
    with TestClient(app_factory()) as client:
        def ask(message):
            payload = {"conversationId": conversation, "message": message}
            response = client.post("/api/v1/sales/chat", json=payload)
            response.raise_for_status()
            return response.json()["data"]

        faq = ask("自主练习选了两个视频，累计时长怎么看？")
        assert "45 至 120 分钟" in faq["reply"] and "来源" not in faq["reply"]
        denied = ask(f"我不方便接电话，不同意老师通过微信 {wechat} 联系我。")
        assert not denied["leadCaptured"]
        message = f"我不能接电话，不过我允许工作人员通过我的微信号 {wechat} 联系我。"
        first, second = ask(message), ask(message)
        assert first["leadCaptured"] and first["leadId"] == second["leadId"]
        assert "通过微信" in first["reply"]
        stop = ask("以前登记过，想撤回后续跟进，该走什么渠道？")
        assert "官方渠道" in stop["reply"] and not stop["leadCaptured"]

    with Session(sales_db) as session:
        lead = session.scalars(select(Lead).where(Lead.conversation_id == conversation)).one()
        assert lead.phone is None and lead.wechat == wechat
        history = session.scalars(select(SalesMessage).where(SalesMessage.conversation_id == conversation))
        assert all(wechat not in item.message for item in history)


def test_customer_journey_through_web_api_and_mysql(sales_db, app_factory):
    with Session(sales_db) as session:
        seed(session)
    cid = f"conv_{uuid4().hex[:12]}"
    with TestClient(app_factory()) as client:
        if app_factory is create_app:
            assert client.get("/").url.path == "/assistant/"
            assert client.get("/assistant/page.mjs").is_success
            assert any(node["subjectName"] == "人工智能" for node in client.get("/assistant/catalog").json())
        assert client.get("/api/v1/health/db").json()["data"]["database"] == "up"

        def ask(message):
            response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})
            assert response.is_success
            return response.json()["data"]

        assert ask("我还不知道该学哪个方向")["courses"] == []
        assert "老师" in ask("还是没想好")["reply"]
        browse = ask("有哪些课程？")
        assert browse["courses"] == [] and browse["subject"] is None
        assert "人工智能" in browse["reply"] and "后端开发" in browse["reply"]
        assert "未列名" not in browse["reply"] and "1514842693166444546" not in browse["reply"]
        primary = ask("人工智能")
        assert primary["courses"] == [] and primary["subSubject"] is None
        assert "大模型应用开发岗" in primary["reply"] and "大模型算法开发岗" in primary["reply"]
        assert "未列名" not in primary["reply"]
        cards = ask("大模型算法开发岗")["courses"]
        assert len(cards) == 4
        transformer = next(c for c in cards if c["courseId"] == "1947866074820304898")
        assert transformer["courseName"] == "第五模块: Transformer热身赛"
        assert transformer["durationMinutes"] == 88
        assert "开票" in ask("能给我开张发票吗？")["reply"]
        assert "开票" in ask("能再讲一遍吗？")["reply"]
        assert "无法承诺录用" in ask("那包就业吗？")["reply"]
        assert ask("预测明天股价")["reply"] == UNSUPPORTED
        unlisted = ask("课程视频能提供英文字幕吗？")
        assert "请联系工作人员核实" in unlisted["reply"]
        assert "来源：FAQ" not in unlisted["reply"]
        assert not unlisted["leadCaptured"]
        assert not ask("别联系我，微信号：case_demo_test")["leadCaptured"]
        message = "我同意老师联系我，微信号：case_demo_test。"
        lead = ask(message)
        assert lead["leadCaptured"] and ask(message)["leadId"] == lead["leadId"]
    with Session(sales_db) as session:
        leads = session.scalars(select(Lead).where(Lead.conversation_id == cid)).all()
        assert len(leads) == 1 and leads[0].vip_reported and leads[0].wechat == "case_demo_test"
        history = session.scalars(select(SalesMessage).where(SalesMessage.conversation_id == cid)
                                  .order_by(SalesMessage.created_at, SalesMessage.id)).all()
        assert [row.role for row in history] == ["user", "assistant"] * 13
        assert all("case_demo_test" not in row.message for row in history)
        assert history[11].sources == [{"sourceType": "faq", "title": "可以开发票吗？"}]
