"""围绕真实课程、访客授权和学校证明的跨轮咨询回归。"""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.application.chat import ChatTurn, SalesChat
from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.db.models import Lead
from shared.infrastructure.memory.in_memory import InMemoryStore


def card(key, name, intro):
    return {"courseId": key, "courseName": name, "intro": intro, "durationMinutes": 100}


@pytest.fixture
def consultation():
    courses = Mock()
    courses.get_all_subject.return_value = [
        {"subjectId": "dev", "subjectName": "开发", "children": [
            {"subSubjectId": s, "subSubjectName": n}
            for s, n in (("web", "前端"), ("lang", "Java"), ("py", "Python 后端"), ("model", "AI 应用"))
        ]}
    ]
    catalog = {
        "web": [card("a", "JavaScript 入门", "页面交互。")],
        "lang": [card("b", "JavaEE 接口基础", "学习接口。")],
        "py": [
            card("c", "Python 服务开发", "讲解数据库和部署。学费 180 元。"),
            card("d", "Python 性能进阶", "介绍并发调优。先修要求为熟悉 Python 语法。"),
        ],
        "model": [card("e", "Agent 实践", "检索增强生成。")],
    }
    courses.get_front_course_list.side_effect = lambda parent, child: catalog[child]
    assistant = SalesChat(
        CustomerLanguage(OfflineSalesModel(), load_questions(), courses=courses),
        courses, InMemoryStore(), faq=FaqAnswers.local().resolve,
        capture=Mock(side_effect=AssertionError("咨询不应触发留资")), save_turn=Mock(),
    )

    def ask(text, cid="one"):
        return assistant.chat(ChatTurn(cid, text))

    return ask, courses, catalog


def test_lookup_distinguishes_results_missing_item_and_unavailable_service(consultation):
    ask, courses, catalog = consultation
    ask("Python 后端")
    result = ask("在售课程里能查到 Java 和 Agent 的课吗？")
    assert "JavaEE 接口基础" in result.reply and "Agent 实践" in result.reply
    assert "JavaScript" not in result.reply and result.state.sub_subject_id == "py"
    assert "没有找到" in ask("请查一下 Rust 相关课程").reply
    catalog["lang"].append(card("x", "Rust 基础", "所有权。"))
    assert "Rust 基础" in ask("请查一下 Rust 相关课程").reply
    courses.get_front_course_list.side_effect = InternalErrorException("down")
    result = ask("请查一下 Rust 相关课程")
    assert "失败" in result.reply and "没有找到" not in result.reply
    assert "课程全名" in ask("课程列表里没找到，是不是服务出错了？").reply


def test_another_course_needs_context_and_uses_current_catalog(consultation):
    ask, _, catalog = consultation
    ask("《Python 性能进阶》这门课讲什么？")
    assert not ask("另外那门课学什么？", cid="other").courses
    other = ask("能说一下另一门课吗？")
    assert [c["courseId"] for c in other.courses] == ["c"]
    assert "部署" in other.reply and "180" not in str(other)
    catalog["py"].clear()
    assert not ask("换一门介绍一下").courses


def test_course_prerequisites_are_not_inferred_from_course_content(consultation):
    ask, *_ = consultation
    missing = ask("《Python 服务开发》需要有什么基础才能上？")
    assert "未" in missing.reply and "先修" in missing.reply and "工作人员" in missing.reply
    assert "熟悉 Python 语法" in ask("《Python 性能进阶》有没有先修要求？").reply
    assert "没有找到" in ask("《不存在》需要什么基础？").reply


def test_prior_experience_and_project_scope_use_live_cards(consultation):
    ask, *_ = consultation
    result = ask("我做过 Java 开发，打算转 Python，请介绍课程内容")
    assert "Java" in result.reply and "部署" in result.reply and "调优" in result.reply
    assert "180" not in str(result) and "保证" not in result.reply
    result = ask("想做电商网站，哪些课程内容和订单管理相关？")
    assert "数据库" in result.reply and "订单" in result.reply and "未" in result.reply
    assert [c["courseId"] for c in result.courses] == ["c"]


def test_project_folder_is_not_a_request_for_the_syllabus(consultation):
    ask, *_ = consultation
    reply = ask("我不太理解项目目录，跟老师沟通需要带自己的代码吗？").reply
    assert "最小示例" in reply and "大纲" not in reply


def test_current_course_survives_an_intervening_faq_but_not_a_direction_change(consultation):
    ask, *_ = consultation
    ask("《Python 服务开发》讲什么？")
    ask("能开发票吗？")
    assert "Python 服务开发" in ask("刚才那门的先修条件是什么？").reply
    assert [c["courseId"] for c in ask("另一门怎么讲的？").courses] == ["d"]
    ask("前端")
    assert "Python" not in ask("剩下的一门是什么？").reply


def test_inventory_and_advice_are_separate_from_quoted_course_details(consultation):
    ask, *_ = consultation
    result = ask("《Python 服务开发》这门课有多久？")
    assert "100 分钟" in result.reply
    assert "JavaEE" not in ask("学 Java 有哪些就业岗位？").reply
    ask("Python 后端")
    assert [c["courseId"] for c in ask("除了《Python 服务开发》，另一门介绍什么？").courses] == ["d"]


def test_guard_invoice_exceptions_but_answer_payer_and_contact_questions(consultation):
    ask, *_ = consultation
    assert "签署" in ask("父母代付，合同签字和发票抬头怎么定？").reply
    assert "可以。" not in ask("家人代付能补开发票吗？").reply
    assert "备注" in ask("可以备注周六让老师联系我吗？").reply


@pytest.mark.parametrize("text", [
    "只有周六周日有空，能自己安排上课吗？", "只有休息日才有时间听课，可以自由安排进度吗？",
])
def test_weekend_availability_is_not_a_request_for_contact_or_teacher_duty(consultation, text):
    ask, *_ = consultation
    reply = ask(text)
    assert "录播" in reply.reply and "备注" not in reply.reply and not reply.lead_id


@pytest.mark.parametrize("text", ["还没决定选哪一行", "暂时不要帮我选具体岗位"])
def test_undecided_customer_can_explore_without_selecting_a_job(consultation, text):
    ask, *_ = consultation
    result = ask(text)
    assert "方向" in result.reply and not result.courses and result.state.sub_subject_id is None


def test_asking_for_assignment_feedback_refers_to_the_previous_attempt(consultation):
    ask, *_ = consultation
    result = ask("我收到作业批注，怎么继续追问这次作业？")
    assert "批注" in result.reply and "思路" in result.reply


@pytest.mark.parametrize(("text", "facts"), [
    ("给老师发调试截图，公司的信息要怎么脱敏？", ("敏感", "最小示例")),
    ("电脑配置不高，训练模型会不会跑不动？", ("显存", "训练", "工作人员")),
    ("我想知道首个上机练习交什么成果？", ("任务", "提交", "课程")),
    ("能在报名之前看项目大纲，了解哪些功能要自己写吗？", ("大纲", "接口", "独立")),
    ("朋友帮我付费，合同和发票该用哪个人的名字？", ("签署", "抬头", "账号")),
    ("申请实习能否得到简历辅导？", ("实习", "简历", "核实")),
    ("考试成绩能换学分或者开结业证明吗？", ("学分", "阶段", "结业", "行业")),
    ("备注写上只接受下午联系行吗？", ("备注", "同意", "联系")),
])
def test_consultations_use_grounded_answers(consultation, text, facts):
    ask, *_ = consultation
    result = ask(text)
    assert result.faq_title and all(fact in result.reply for fact in facts)
    assert "根据资料" not in result.reply and "来源" not in result.reply
    assert ask("能再说一次吗？").reply == result.reply


def test_contact_preferences_only_saved_when_explicitly_submitted(sales_db, app_factory):
    with TestClient(app_factory()) as client:
        cid = f"conv_{uuid4().hex[:12]}"

        def ask(text):
            body = {"conversationId": cid, "message": text}
            return client.post("/api/v1/sales/chat", json=body).json()["data"]

        assert not ask("我想在备注里写上仅周六方便回电，可以吗？")["leadCaptured"]
        with Session(sales_db) as db:
            assert db.scalar(select(Lead)) is None
        assert ask("同意老师联系我，微信号 test_client_8，备注：只在周五下午联系")["leadCaptured"]
        with Session(sales_db) as db:
            lead = db.scalars(select(Lead).where(Lead.conversation_id == cid)).one()
            assert lead.remark == "只在周五下午联系"
