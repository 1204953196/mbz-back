import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from contexts.sales_assistant.domain.catalog_questions import prerequisite_answer
from contexts.sales_assistant.domain.course_details import (
    bare_course_name,
    course_detail_question,
    course_goal,
    course_relevance,
    course_title_matches,
)
from contexts.sales_assistant.domain.recommendation import sanitize_course_intro
from contexts.sales_assistant.infrastructure.milvus import get_sales_vectors
from scripts.seed_data import COURSE_CATALOG, COURSE_SEED, prepare_sales_catalog
from shared.infrastructure.db.models import Course


@pytest.mark.parametrize("question", [
    "推荐一门课", "推荐几门课程", "想学编程，学费多少钱？", "我想了解 Go 后端",
])
def test_unspecified_or_unrelated_query_is_not_a_course_goal(question):
    assert course_goal(question) is None
    assert course_detail_question(question) is None


def test_technical_term_and_prerequisite_must_have_evidence():
    assert course_relevance("智能体开发", "智能停车场系统开发", 0.55) == 0
    assert course_relevance("智能体开发", "智能体开发与推理部署", 0.43) > 0
    assert course_relevance("Go", "Django", 0.5) == 0
    assert "无法" in prerequisite_answer("不适合零基础学习。")
    assert prerequisite_answer("本课程适合零基础学习。") == "适合零基础学习。"
    assert course_detail_question("再详细介绍一下", "Go 进阶") == ("Go 进阶", "intro", True)
    assert course_detail_question("这门课能不能介绍一下", "Go 进阶") == ("Go 进阶", "intro", True)


def test_compound_goals_compare_each_skill_with_course_contents():
    assert course_goal("推荐一门讲解文件读写的课程") == "文件读写"
    assert course_goal("我想学日期选择控件，有哪些课？") == "日期选择控件"
    assert course_relevance("数组与链表", "链表结构、数组", 0.0) > 0
    assert course_relevance("服务搜索以及数据分析", "搜索和数据分析", 0.31) > 0
    assert course_relevance("安全性机制和模型架构", "模型的基础架构、关键机制", 0.49) > 0
    assert course_relevance("Go与缓存", "Django 缓存", 0.51) == 0
    assert course_relevance("数组与摄影", "数组与链表", 0.42) == 0
    assert course_relevance("图像处理工具", "图像处理、排版和绘图工具", 0.0) > 0
    assert course_relevance("图像处理工具", "图像处理。下一节介绍开发工具", 0.0) == 0


def test_polite_followup_preserves_only_a_known_course():
    question = "您能再介绍一下这门课吗？"
    assert course_detail_question(question, "入门实战") == ("入门实战", "intro", True)
    assert course_detail_question(question) is None
    assert course_detail_question("《入门实战》这门课时长多少分钟？") == ("入门实战", "duration", True)


def test_direct_name_matching_respects_word_boundaries_and_contact_details():
    assert bare_course_name("  Ｃ＋＋银行排队项目？") == "C++银行排队项目"
    for message in ("可以开发票吗？", "要多少钱", "13812345678", "微信号：qa_student_03", "不要联系我"):
        assert bare_course_name(message) is None
    assert course_title_matches("知识图谱", "第九模块：杏林知识图谱", bare=True)
    assert course_title_matches("vue", "VueJS深度讲解", bare=True)
    assert course_title_matches("大模型微调技术课程", "第十模块：大模型微调技术", bare=True)
    assert course_title_matches("第十模块:大模型微调技术课程", "第十模块：大模型微调技术", bare=True)
    assert course_title_matches("物业管理系统", "SpringBoot实战项目（物业管理系统）", bare=True)
    assert course_title_matches("入门课", "入门课", bare=True)
    assert not course_title_matches("ai", "LangChain与Agent全栈实战", bare=True)
    assert not course_title_matches("go", "Django开发", bare=True)
    assert not course_title_matches("java", "JavaScript基础", bare=True)
    assert not course_title_matches("开发", "微服务开发", bare=True)


def test_course_name_alone_returns_the_full_intro_in_the_portal_reply(sales_db, app_factory, monkeypatch):
    with Session(sales_db) as session:
        prepare_sales_catalog(session)

    search = Mock(return_value=[])
    monkeypatch.setattr(get_sales_vectors(), "search", search)
    catalog = json.loads(COURSE_CATALOG.read_text(encoding="utf-8"))
    with TestClient(app_factory()) as client:
        for course in [*catalog, *COURSE_SEED]:
            response = client.post("/api/v1/sales/chat", json={
                "message": course["name"], "conversationId": f"conv_{uuid4().hex[:12]}",
            })
            assert response.status_code == 200
            result = response.json()["data"]
            assert result["intent"] == "course_intro", course["name"]
            assert [item["courseId"] for item in result["courses"]] == [course["id"]]
            assert result["courses"][0]["intro"]
            assert sanitize_course_intro(course["intro"]) in result["reply"]
            assert course["name"] in result["reply"] and "来源" not in result["reply"]
            assert "sources" not in result and not result["leadCaptured"]
    search.assert_not_called()


def test_discover_by_goal_then_ask_for_details(sales_db, app_factory, monkeypatch):
    with Session(sales_db) as session:
        prepare_sales_catalog(session)
        course = session.get(Course, "2033791137406443522")
        title = course.name
        direction = course.sub_subject_name

    def search(query, top_k, collection, threshold=None):
        assert collection == "sales_courses"
        assert "医疗问答" in query
        return [
            {"score": 0.99, "metadata": {"courseId": "deleted"}},
            {"score": 0.92, "metadata": {"courseId": "2033791137406443522"}},
        ]

    monkeypatch.setattr(get_sales_vectors(), "search", search)
    with TestClient(app_factory()) as client:
        conversation = f"conv_{uuid4().hex[:12]}"

        def ask(message):
            response = client.post("/api/v1/sales/chat", json={
                "message": message, "conversationId": conversation,
            })
            assert response.status_code == 200
            return response.json()["data"]

        result = ask("想做医疗问答系统，有什么课程推荐？")
        assert title not in result["reply"] and direction in result["reply"]
        assert not result["courses"] and "deleted" not in str(result)
        matched = ask(direction)
        assert [card["courseName"] for card in matched["courses"]] == [title]
        detail = ask(f"介绍一下《{title}》")
        assert "知识图谱" in detail["reply"] and len(detail["courses"]) == 1
        assert "来源" not in detail["reply"] and "score" not in str(detail)
        assert ask("想做医疗问答系统，有什么课程推荐？")["courses"] == detail["courses"]


def test_detail_rereads_mysql_and_filters_promises(sales_db, app_factory):
    with Session(sales_db) as session:
        prepare_sales_catalog(session)
        course = session.get(Course, "1947866074820304898")
        course.intro = "根据资料说，重点讲解注意力机制。保证就业。\n来源：FAQ《内部课程》"
        session.commit()
    with TestClient(app_factory()) as client:
        result = client.post("/api/v1/sales/chat", json={
            "message": "请介绍一下 Transformer热身赛", "conversationId": f"conv_{uuid4().hex[:12]}",
        }).json()["data"]
        assert result["reply"] == "《第五模块: Transformer热身赛》重点讲解注意力机制。"
        assert result["courses"][0]["intro"] == "重点讲解注意力机制。"
