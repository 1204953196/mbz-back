"""FR-006：通过团队 FastAPI 入口核对响应和数据库中的同一轮问答。"""

import json
import re
from datetime import datetime
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from starlette.routing import Match

from api.dependencies import get_llm, get_memory, get_session
from api.main import create_app
from api.routes import sales
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from contexts.sales_assistant.interface.dependencies import get_courses
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.models.sales_messages import SalesMessage
from shared.infrastructure.db.models.teaching_messages import TeachingMessage
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.memory.in_memory import InMemoryStore

PATH = "/api/v1/sales/chat"
FIRST = "conv_21b5e2fedb19"
NEXT = "conv_53b2dc9cd169"


@pytest.fixture
def rig(sales_db):
    engine = sales_db
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        db.add(Course(
            id="1947866074820304898", name="Go 工程", subject_id="sub_backend", subject_name="后端开发",
            sub_subject_id="sub_go", sub_subject_name="Go 后端", duration_minutes=96, intro="介绍并发。",
        ))
        db.add(TeachingMessage(
            id="msg_987654321abc", conversation_id=FIRST, user_id="009007199254740993",
            role="user", message="助教记录",
        ))

    def db_session():
        with sessions() as db:
            yield db

    app = create_app()
    llm = FakeLLMAdapter(default_response='{"intent":"direction_guide"}')
    memory = InMemoryStore()
    app.dependency_overrides.update(
        {get_session: db_session, get_llm: lambda: llm, get_memory: lambda: memory}
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, sessions, llm, memory
    finally:
        engine.dispose()


def assert_trace(response):
    body = response.json()
    assert set(body) == {"code", "message", "data", "traceId"}
    assert body["traceId"] and body["traceId"] == response.headers["X-Trace-Id"]


def test_two_turns_then_reopen(rig):
    client, sessions, llm, _ = rig
    payloads = [
        {"conversationId": FIRST, "userId": None, "message": "这个方向怎么选？",
         "context": {"subjectId": "sub_backend", "subSubjectId": None}},
        {"conversationId": FIRST, "message": "Go 后端"},
        {"conversationId": NEXT, "message": "有哪些方向？", "userId": "009007199254740993"},
    ]
    llm.set_responses(['{"intent":"direction_guide"}', '{"intent":"course_intro"}',
                       '{"reply":"《Go 工程》介绍并发。"}', '{"intent":"direction_guide"}'])
    replies = []
    for index, payload in enumerate(payloads):
        response = client.post(PATH, json=payload)
        assert response.status_code == 200
        assert_trace(response)
        assert response.json()["data"]["sessionId"] == payload["conversationId"]
        assert response.json()["code"] == 0 and response.json()["message"] == "ok"
        data = response.json()["data"]
        assert set(data) == {
            "reply", "intent", "subject", "subSubject",
            "courses", "leadCaptured", "leadId", "sessionId",
        }
        assert data["leadId"] is None and data["leadCaptured"] is False
        replies.append(data)
        with sessions() as db:
            history = ConversationRepository(db).history(payload["conversationId"])
            expected = list(zip(payloads[:index + 1], replies, strict=True))
            assert [(row.role, row.message) for row in history] == [
                pair for request, reply in expected if request["conversationId"] == payload["conversationId"]
                for pair in [("user", request["message"]), ("assistant", reply["reply"])]
            ]
            assert all(row.sources is None for row in history)
            assert all(re.fullmatch(r"msg_[0-9a-f]{12}", row.id) and row.created_at for row in history)
            assert all(row.user_id == payload.get("userId") for row in history)
    assert replies[0]["subject"] == {"subjectId": "sub_backend", "subjectName": "后端开发"}
    assert replies[0]["subSubject"] is None
    assert replies[1]["subSubject"] == {"subSubjectId": "sub_go", "subSubjectName": "Go 后端"}
    assert replies[1]["courses"] == [{"courseId": "1947866074820304898", "courseName": "Go 工程",
                                     "durationMinutes": 96, "coverUrl": None, "intro": "介绍并发。"}]
    assert replies[2]["subject"] is None and replies[2]["subSubject"] is None
    with sessions() as db:
        assert len(ConversationRepository(db).history(FIRST)) == 4
        assert db.scalar(select(TeachingMessage.id).where(TeachingMessage.conversation_id == FIRST))


def test_history_preserves_microseconds_before_sorting_random_ids(sales_db):
    times = [datetime(2026, 12, 10, 12, 0, 0, us) for us in (100000, 100001)]
    with sessionmaker(sales_db).begin() as db:
        ids = ("msg_ffffffffffff", "msg_000000000000")
        for msg_id, role, stamp in zip(ids, ("user", "assistant"), times, strict=True):
            db.add(SalesMessage(
                id=msg_id, conversation_id=FIRST, role=role, message=role, created_at=stamp,
            ))
    with sessionmaker(sales_db)() as db:
        rows = ConversationRepository(db).history(FIRST)
        assert [r.created_at for r in rows] == times
        assert [r.role for r in rows] == ["user", "assistant"]


def test_second_insert_failure_rolls_back_request_only(rig):
    client, sessions, _, memory = rig
    first = client.post(PATH, json={"conversationId": FIRST, "message": "想了解后端开发"})
    assert first.status_code == 200
    before = memory.get("sales:" + FIRST)
    # 触发器位于 MySQL 内部，第二条 INSERT 到达数据库时才失败。
    with sessions.begin() as db:
        db.connection().exec_driver_sql("""
            CREATE TRIGGER reject_assistant BEFORE INSERT ON sales_messages FOR EACH ROW
            BEGIN IF NEW.role = 'assistant' THEN SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'test second insert failed'; END IF; END
        """)
    payload = {"conversationId": FIRST, "message": "Go 后端"}
    response = client.post(PATH, json=payload, headers={"X-Trace-Id": "b41263ecf653"})
    assert response.status_code == 500 and response.json()["code"] == 50000
    assert response.json()["data"] is None
    assert_trace(response)
    assert response.json()["traceId"] == "b41263ecf653"
    assert memory.get("sales:" + FIRST) == before
    with sessions() as db:
        assert [r.message for r in ConversationRepository(db).history(FIRST)] == [
            "想了解后端开发", first.json()["data"]["reply"],
        ]


def test_missing_message_uses_shared_handler_without_writing(rig):
    client, sessions, llm, _ = rig
    response = client.post(PATH, json={"conversationId": FIRST})
    assert response.status_code == 400 and response.json()["code"] == 40000
    assert_trace(response)
    assert [item["loc"] for item in response.json()["data"]] == [["body", "message"]]
    assert llm.call_count == 0
    with sessions() as db:
        assert ConversationRepository(db).history(FIRST) == []


def test_faq_and_lead_use_real_handlers_and_same_conversation(rig):
    client, sessions, llm, _ = rig
    llm.set_responses([
        '{"intent":"enrollment_faq"}', '{"reply":"可以，下单后联系客服登记开票信息。"}',
        '{"intent":"lead_capture"}',
        json.dumps({
            "phone": None, "wechat": "fixture_chat", "intentSubject": None,
            "intentPosition": None, "remark": None,
        }),
    ])
    faq = client.post(PATH, json={"conversationId": FIRST, "message": "可以开发票吗？"})
    with sessions() as db:
        question, answer = ConversationRepository(db).history(FIRST)
        assert question.sources is None
        assert answer.sources == [{"title": "可以开发票吗？"}]
    assert faq.status_code == 200
    assert faq.json()["data"]["reply"].endswith("来源：FAQ《可以开发票吗？》")
    response = client.post(
        PATH, json={"conversationId": FIRST, "message": "我同意老师联系我，微信 fixture_chat。"}
    )
    assert_trace(response)
    assert response.status_code == 200 and response.json()["data"]["leadCaptured"]
    with sessions() as db:
        lead = db.scalars(select(Lead)).one()
        assert lead.id == response.json()["data"]["leadId"] and lead.conversation_id == FIRST
        assert len(ConversationRepository(db).history(FIRST)) == 4


def test_sales_post_registered_once(rig):
    client, *_ = rig
    scope = {"type": "http", "path": PATH, "root_path": "", "method": "POST"}
    assert sum(route.matches(scope)[0] == Match.FULL for route in client.app.routes) == 1
    matched = sum(
        getattr(route, "path", None) == "/chat" and "POST" in route.methods
        for route in sales.router.routes
    )
    assert matched == 1


def test_guest_without_user_id_persists_turn_but_not_lead_when_extraction_fails(rig):
    client, sessions, llm, _ = rig
    llm.set_responses(['{"intent":"lead_capture"}', "not JSON", '{"phone":12345678901}'])
    message = "我同意老师联系我，微信号：demo_contact_01。"
    response = client.post(PATH, json={"conversationId": FIRST, "message": message})

    assert response.status_code == 200
    assert_trace(response)
    data = response.json()["data"]
    assert data["sessionId"] == FIRST and data["intent"] == "lead_capture"
    assert data["leadCaptured"] is False and data["leadId"] is None
    assert "重新填写" in data["reply"]
    assert llm.call_count == 3
    with sessions() as db:
        assert db.scalars(select(Lead)).all() == []
        history = ConversationRepository(db).history(FIRST)
        assert [(row.role, row.message, row.user_id) for row in history] == [
            ("user", message, None), ("assistant", data["reply"], None),
        ]


def test_valid_direction_without_matching_courses_returns_empty_list(rig):
    client, _, llm, _ = rig
    courses = Mock(spec=CourseApiPort)
    courses.get_all_subject.return_value = [
        {"subjectId": "sub_backend", "subjectName": "后端开发", "children": [
            {"subSubjectId": "sub_go", "subSubjectName": "Go 后端"},
        ]},
    ]
    courses.get_front_course_list.return_value = []
    client.app.dependency_overrides[get_courses] = lambda: courses
    llm.set_responses(['{"intent":"course_intro"}'])

    response = client.post(PATH, json={
        "conversationId": FIRST, "message": "我想了解 Go 后端",
        "context": {"subjectId": "sub_backend", "subSubjectId": "sub_go"},
    })

    assert response.status_code == 200
    assert_trace(response)
    data = response.json()["data"]
    assert data["intent"] == "course_intro" and data["sessionId"] == FIRST
    assert data["courses"] == []
    assert "没有匹配" in data["reply"] and "联系方式" in data["reply"]
    courses.get_front_course_list.assert_called_once_with("sub_backend", "sub_go")


def test_expired_memory_restarts_direction_in_same_http_session(rig, monkeypatch):
    from shared.infrastructure.memory import in_memory

    client, _, llm, _ = rig
    now = 1000.0
    monkeypatch.setattr(in_memory, "time", Mock(monotonic=lambda: now))
    llm.set_responses(['{"intent":"course_intro"}', '{"reply":"《Go 工程》介绍并发。"}'])
    first = client.post(PATH, json={"conversationId": FIRST, "message": "Go 后端"})
    assert first.status_code == 200
    assert first.json()["data"]["courses"][0]["courseId"] == "1947866074820304898"

    request = {"conversationId": FIRST, "message": "还有什么可选？"}
    now += 1799
    before_expiry = client.post(PATH, json=request)
    assert before_expiry.status_code == 200
    assert before_expiry.json()["data"]["subSubject"]["subSubjectId"] == "sub_go"

    # 成功的追问会续期。以该轮为基准推进到完整 TTL。
    now += 1800
    expired = client.post(PATH, json=request)
    assert expired.status_code == 200
    assert_trace(expired)
    data = expired.json()["data"]
    assert data["sessionId"] == FIRST
    assert data["subject"] is None and data["subSubject"] is None
    assert data["courses"] == [] and "学习方向" in data["reply"]
