"""冻结端口契约单测（02 文档 §5）。"""

from __future__ import annotations

from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.self_practice.domain.ports import (
    GradeResult,
    GradingPort,
    Question,
    QuestionGenerationPort,
    QuestionPlan,
)
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMPort


def test_question_plan_defaults_to_zero():
    plan = QuestionPlan()
    assert (plan.multi_choice, plan.short_answer, plan.code_fill, plan.scenario) == (0, 0, 0, 0)


def test_question_structure_fields():
    question = Question(
        question_type="multi_choice",
        stem="题干",
        options=[{"label": "A", "text": "选项"}],
        blanks=[],
        reference_answer={"indexes": [0, 2]},
    )
    assert question.question_type == "multi_choice"
    assert question.reference_answer["indexes"] == [0, 2]


def test_grade_result_defaults():
    result = GradeResult(question_id="q_1", is_correct=False, score=0)
    assert result.error_code is None
    assert result.feedback == ""


def test_llm_port_protocol_accepts_fake():
    assert isinstance(FakeLLMAdapter(), LLMPort)


def test_course_api_port_is_protocol():
    assert hasattr(CourseApiPort, "get_all_subject")
    assert hasattr(CourseApiPort, "get_front_course_list")


def test_question_generation_port_is_protocol():
    assert hasattr(QuestionGenerationPort, "plan_counts")
    assert hasattr(QuestionGenerationPort, "generate")
    assert hasattr(QuestionGenerationPort, "generate_chapter_exam")


def test_grading_port_is_protocol():
    assert hasattr(GradingPort, "grade")
