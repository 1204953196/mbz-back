import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure.customer_questions import (
    UNSUPPORTED,
    CustomerLanguage,
    load_questions,
)
from scripts.demo_sales import DemoLLM
from scripts.sales_assistant import create_app
from scripts.seed_data import seed
from shared.infrastructure.db.models import Lead, SalesMessage
from shared.infrastructure.llm.fake import FakeLLMAdapter

ROOT = Path(__file__).resolve().parents[3]


def test_all_preset_questions_resolve_and_unknown_is_honest():
    bank = load_questions()
    aliases = json.loads((ROOT / "data/sales_questions.json").read_text(encoding="utf-8"))
    for title in bank.titles:
        assert bank.match(title) == title
    for expected, questions in aliases.items():
        for question in questions:
            assert bank.match(question) == expected
    local = CustomerLanguage(DemoLLM(), bank)
    for question in ["今天股票会涨吗", "给我写一个 Go 爬虫", "发票丢了能补开去年的专票吗"]:
        assert local.classify(question, {}).notice == UNSUPPORTED


def test_optional_model_can_only_select_a_supported_answer():
    model = FakeLLMAdapter(responses=['{"route":"可以开发票吗？"}', '{"route":"保证获得年薪百万"}'])
    language = CustomerLanguage(model, load_questions(), model_routing=True)
    assert language.classify("财务要凭据，我可以拿到什么？", {}).faq_title == "可以开发票吗？"
    assert language.classify("讲一个神奇故事", {}).notice == UNSUPPORTED


def test_customer_journey_through_web_api_and_mysql(sales_db):
    with Session(sales_db) as session:
        seed(session)
    cid = "conv_3a25876bc3fd"
    with TestClient(create_app()) as client:
        assert client.get("/").url.path == "/assistant/"
        assert client.get("/assistant/page.mjs").is_success
        assert client.get("/api/v1/health/db").json()["data"]["database"] == "up"

        def ask(message):
            response = client.post("/api/v1/sales/chat", json={"conversationId": cid, "message": message})
            assert response.is_success
            return response.json()["data"]

        assert len(ask("有哪些课程？")["courses"]) == 2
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
        assert len(leads) == 1 and leads[0].vip_reported
        history = session.scalars(select(SalesMessage).where(SalesMessage.conversation_id == cid)
                                  .order_by(SalesMessage.created_at, SalesMessage.id)).all()
        assert [row.role for row in history] == ["user", "assistant"] * 8
        assert history[3].sources == [{"title": "可以开发票吗？"}]
