"""Verify scoring, missing answers, and per-question LLM failure isolation."""

import pytest

from contexts.exam_grading.domain.scoring import grade_choice, grade_code
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.self_practice.domain.ports import TaskLeaseLost
from shared.infrastructure.llm.fake import FakeLLMAdapter


def test_mixed_grading_preserves_order_and_isolates_a_bad_model_result():
    llm = FakeLLMAdapter(
        ["invalid", '{"score": 2}', '{"score": 0.5, "is_correct": false, "feedback": "Partial"}']
    )
    adapter = GradingAdapter(llm)
    questions = [
        {"questionId": "choice", "questionType": "multi_choice", "referenceAnswer": {"indexes": [0, 2]}},
        {"questionId": "essay", "questionType": "short_answer", "referenceAnswer": {"points": ["point"]}},
        {"questionId": "code", "questionType": "code_fill", "referenceAnswer": {"values": ["a + b", "Name"]}},
        {"questionId": "scenario", "questionType": "scenario", "referenceAnswer": {"points": ["point"]}},
        {"questionId": "empty", "questionType": "short_answer", "referenceAnswer": {"points": ["point"]}},
    ]
    answers = [
        {"questionId": "scenario", "answer": "A plan"},
        {"questionId": "code", "answer": [" a  + b ", "Name"]},
        {"questionId": "choice", "answer": [2, 0]},
        {"questionId": "essay", "answer": "An explanation"},
    ]
    grades = adapter.grade(questions, answers)
    assert [grade.question_id for grade in grades] == [question["questionId"] for question in questions]
    assert [grade.score for grade in grades] == [1, 0, 1, 0.5, 0]
    assert grades[1].error_code == "50003"
    assert grades[1].feedback == "批改异常，已转人工"
    assert grades[2].error_code is None
    assert grades[4].error_code is None
    assert llm.call_count == 3
    assert all(call["response_format"] == "json_object" for call in llm.calls)


@pytest.mark.parametrize(
    ("answer", "correct"),
    [([2, 0], True), ([0], False), ([0, 1, 2], False), ([False, 2], False)],
)
def test_choice_requires_exact_option_set(answer, correct):
    """选项次序不影响成绩，漏选、多选和布尔值均判错。"""
    assert grade_choice(answer, [0, 2]) is correct


@pytest.mark.parametrize(
    ("answer", "correct"),
    [
        (["  item  + index ", "Count"], True),
        (["item + index", "count"], False),
        (["Count", "item + index"], False),
        (["item + index"], False),
    ],
)
def test_code_fill_keeps_case_and_position(answer, correct):
    """空白可以归一化，空位数量、顺序和大小写必须匹配。"""
    assert grade_code(answer, ["item + index", "Count"]) is correct


def test_grading_lease_loss_is_not_degraded():
    class LeaseLostModel(FakeLLMAdapter):
        def chat(self, *args, **kwargs):
            raise TaskLeaseLost()

    adapter = GradingAdapter(LeaseLostModel())
    questions = [
        {"questionId": "essay", "questionType": "short_answer", "referenceAnswer": {"points": ["point"]}}
    ]
    with pytest.raises(TaskLeaseLost):
        adapter.grade(questions, [{"questionId": "essay", "answer": "answer"}])
