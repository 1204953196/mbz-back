"""在两个正式入口上按学生原稿的业务事实验收 FAQ。"""

import json
import re
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure.customer_questions import QuestionBank
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.faq_corpus import PUBLISHED_FAQ, STUDENT_SOURCE, render_sales_faq
from shared.infrastructure.db.models import SalesMessage

FACTS_PATH = Path(__file__).with_name("fixtures") / "student_faq_expectations.json"
FACTS = json.loads(FACTS_PATH.read_text(encoding="utf-8"))
CONTRADICTIONS = {
    "课程涉及哪些内容？学习范围是什么？": [r"Go 课程"],
    "学习这个能达到什么程度？就业前景如何？能进什么样的公司？": [r"保证录用", r"进中大型互联网公司没问题"],
    "学费多少钱？怎么收费？": [r"(?:现价|本期售价|本期学费)(?:是|为)?\s*12,?800"],
    "课程有效期 24 个月是什么意思？服务多久？": [r"到期后(?:就)?不能回看", r"所有服务终生免费"],
    "AI会是泡沫吗？会不会我学习完了没多久就失业了？": [r"119%", r"18\s*倍", r"保证不会失业"],
}


def test_published_faq_and_acceptance_cases_cover_the_reviewed_student_source():
    original = STUDENT_SOURCE.read_text(encoding="utf-8")
    assert set(re.findall(r"^### (.+)$", original, re.MULTILINE)) == set(FACTS)
    assert PUBLISHED_FAQ.read_text(encoding="utf-8") == render_sales_faq(STUDENT_SOURCE)


def test_all_published_answers_address_students_directly():
    faq = FaqAnswers.local()
    for title in re.findall(r"^## Q: (.+)$", render_sales_faq(STUDENT_SOURCE), re.MULTILINE):
        reply = faq.answer(title)
        assert reply and title not in reply
        assert not re.search(r"来源[：:]|FAQ|原稿|原资料|原班型|根据资料|资料(?:里|说|写|列|显示)", reply)
        assert not re.search(r"你|聊聊|说说|查一下|确认不了|还得|卡住|就行|跑起来", reply)


def test_changed_source_with_the_same_title_requires_review(tmp_path):
    source = tmp_path / "student.md"
    text = STUDENT_SOURCE.read_text(encoding="utf-8")
    assert "24 个月" in text
    source.write_text(text.replace("24 个月", "12 个月"), encoding="utf-8")
    with pytest.raises(ValueError, match="原稿已变化"):
        render_sales_faq(source)


def ask(client, engine, message, expected_title):
    payload = {"conversationId": f"conv_{uuid4().hex[:12]}", "message": message}
    response = client.post("/api/v1/sales/chat", json=payload)
    response.raise_for_status()
    data = response.json()
    assert data["code"] == 0 and data["data"]["sessionId"] == payload["conversationId"]
    reply = data["data"]["reply"]
    assert "来源" not in reply and expected_title not in reply
    with Session(engine) as session:
        saved = session.scalars(select(SalesMessage).where(
            SalesMessage.conversation_id == payload["conversationId"], SalesMessage.role == "assistant",
        )).one()
        assert saved.sources == [{"sourceType": "faq", "title": expected_title}]
        assert saved.message == reply
    return reply


@pytest.mark.parametrize("title", FACTS)
def test_student_faq_facts_survive_full_and_individual_questions(sales_db, app_factory, title):
    questions = [title, *(part + "？" for part in title.split("？") if part)]
    with TestClient(app_factory()) as client:
        for message in dict.fromkeys(questions):
            body = ask(client, sales_db, message, title)
            missing = [fact for fact in FACTS[title] if not re.search(fact, body)]
            assert not missing, (message, missing, body)
            for claim in CONTRADICTIONS.get(title, ()):
                assert not re.search(claim, body), (message, claim, body)


def test_course_catalog_comparison_has_its_own_answer(sales_db, app_factory):
    with TestClient(app_factory()) as client:
        body = ask(
            client, sales_db,
            "同学发了个“大模型全栈班”的介绍，怎么我在这里看到的是 Go 课程？你能帮我分清是哪份资料吗？",
            "大模型全栈班资料和页面里的 Go 课程是什么关系？",
        )
    assert "大模型全栈班" in body and "Go 课程" in body and "当前选定方向" in body


def test_shared_title_fragment_does_not_select_an_arbitrary_answer():
    titles = ["直播答疑怎么办理？需要预约吗？", "更换老师怎么办理？需要预约吗？"]
    bank = QuestionBank(titles, {})
    assert bank.match("需要预约吗？") is None
    assert bank.match("请问直播答疑怎么办理？") == titles[0]
