"""FR-006：通过团队 FastAPI 入口核对响应和数据库中的同一轮问答。"""

import json
import re

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.routing import Match

from api.dependencies import get_llm, get_memory, get_session
from api.main import create_app
from api.routes import sales
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from shared.infrastructure.db.base import Base
from shared.infrastructure.db.models.conversation_messages import ConversationMessage
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.memory.in_memory import InMemoryStore

PATH = "/api/v1/sales/chat"
FIRST = "conv_21b5e2fedb19"
NEXT = "conv_53b2dc9cd169"


@pytest.fixture
def rig():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        db.add(Course(
            id="cou_0123456789ab", name="Go 工程", subject_id="sub_backend", subject_name="后端开发",
            sub_subject_id="sub_go", sub_subject_name="Go 后端", duration_minutes=96, intro="介绍并发。",
        ))
        db.add(ConversationMessage(
            id="msg_987654321abc", conversation_id=FIRST, user_id="stu_123456789abc",
            role="user", message="助教记录", source="teaching",
        ))

    def db_session():
        with sessions() as db:
            yield db

    app = create_app()
    llm = FakeLLMAdapter(default_response='{"intent":"direction_guide"}')
    memory = InMemoryStore()
    app.dependency_overrides.update({get_session: db_session, get_llm: lambda: llm, get_memory: lambda: memory})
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
        {"conversationId": NEXT, "message": "有哪些方向？", "userId": "stu_123456789abc"},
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
        assert set(data) == {"reply", "intent", "subject", "subSubject", "courses", "leadCaptured", "leadId", "sessionId"}
        assert data["leadId"] is None and data["leadCaptured"] is False
        replies.append(data)
        with sessions() as db:
            history = ConversationRepository(db).history(payload["conversationId"])
            expected = list(zip(payloads[:index + 1], replies, strict=True))
            assert [(row.role, row.message) for row in history] == [
                pair for request, reply in expected if request["conversationId"] == payload["conversationId"]
                for pair in [("user", request["message"]), ("assistant", reply["reply"])]
            ]
            assert all(row.source == "sales" and row.sources is None for row in history)
            assert all(re.fullmatch(r"msg_[0-9a-f]{12}", row.id) and row.created_at for row in history)
            assert all(row.user_id == payload.get("userId") for row in history)
    assert replies[0]["subject"] == {"subjectId": "sub_backend", "subjectName": "后端开发"}
    assert replies[0]["subSubject"] is None
    assert replies[1]["subSubject"] == {"subSubjectId": "sub_go", "subSubjectName": "Go 后端"}
    assert replies[1]["courses"] == [{"courseId": "cou_0123456789ab", "courseName": "Go 工程",
                                     "durationMinutes": 96, "coverUrl": None, "intro": "介绍并发。"}]
    assert replies[2]["subject"] is None and replies[2]["subSubject"] is None
    with sessions() as db:
        assert len(ConversationRepository(db).history(FIRST)) == 4
        assert db.scalar(select(ConversationMessage.id).where(ConversationMessage.source == "teaching"))


def test_second_insert_failure_rolls_back_request_only(rig):
    client, sessions, _, memory = rig
    first = client.post(PATH, json={"conversationId": FIRST, "message": "想了解后端开发"})
    assert first.status_code == 200
    before = memory.get("sales:" + FIRST)
    # 触发器位于 SQLite 内部，第二条 INSERT 到达数据库时才失败。
    with sessions.begin() as db:
        db.connection().exec_driver_sql("""
            CREATE TRIGGER reject_assistant BEFORE INSERT ON conversation_messages
            WHEN NEW.role = 'assistant'
            BEGIN SELECT RAISE(ABORT, 'test second insert failed'); END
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
        '{"intent":"lead_capture"}', json.dumps({"phone": None, "wechat": "fixture_chat", "intentSubject": None,
                                               "intentPosition": None, "remark": None}),
    ])
    faq = client.post(PATH, json={"conversationId": FIRST, "message": "可以开发票吗？"})
    assert faq.status_code == 200
    assert faq.json()["data"]["reply"].endswith("来源：FAQ《可以开发票吗？》")
    response = client.post(PATH, json={"conversationId": FIRST, "message": "我同意老师联系我，微信 fixture_chat。"})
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
    assert sum(getattr(route, "path", None) == "/chat" and "POST" in route.methods for route in sales.router.routes) == 1
