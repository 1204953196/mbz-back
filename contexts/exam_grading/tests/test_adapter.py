"""Verify scoring, missing answers, and per-question LLM failure isolation."""

import json
from threading import Barrier, Event

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from contexts.exam_grading.domain.scoring import grade_choice, grade_code
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.self_practice.domain.ports import TaskLeaseLost
from shared.infrastructure.llm.fake import FakeLLMAdapter


def test_mixed_grading_preserves_order_and_isolates_a_bad_model_result():
    llm = FakeLLMAdapter(
        ["invalid", '{"score": 2}', '{"score": 0.5, "is_correct": false, "feedback": "Partial"}']
    )
    adapter = GradingAdapter(llm, concurrency=1)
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
    assert grades[1].feedback == "批改未完成，请重新提交"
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


@pytest.mark.parametrize("limit", [0, 4, True, 1.5])
def test_invalid_concurrency_rejected(limit):
    with pytest.raises(ValueError):
        GradingAdapter(FakeLLMAdapter(), concurrency=limit)


def test_interrupted_wave_restores_completed_marks_and_preserves_order():
    persisted = Event()
    simultaneous = Barrier(3, timeout=5)
    saved = set()

    class ObservedSaver(InMemorySaver):
        def put_writes(self, config, writes, task_id, task_path=""):
            super().put_writes(config, writes, task_id, task_path)
            for channel, value in writes:
                if channel == "__return__":
                    saved.add(value["question_id"])
                    if saved == {"0", "2"}:
                        persisted.set()

    class Grader(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            simultaneous.wait()
            if json.loads(messages[1]["content"])["answer"] == "answer1":
                assert persisted.wait(5)
                raise RuntimeError("interrupted")
            return super().chat(messages, **kwargs)

    data = [dict(question_id=str(i), question_type="short_answer", reference_answer={}) for i in range(3)]
    answers = [dict(question_id=str(i), answer=f"answer{i}") for i in range(3)]
    good = json.dumps(dict(score=1, is_correct=True, feedback="ok"))
    saver = ObservedSaver()
    adapter = GradingAdapter(
        Grader(default_response=good), checkpointer=saver, execution_id="test", concurrency=3
    )
    with pytest.raises(RuntimeError, match="interrupted"):
        adapter.grade(data, answers)
    resumed = FakeLLMAdapter([good])
    grades = GradingAdapter(resumed, checkpointer=saver, execution_id="test", concurrency=1).grade(
        data, answers
    )
    assert resumed.call_count == 1
    assert json.loads(resumed.last_messages[1]["content"])["answer"] == "answer1"
    assert [grade.question_id for grade in grades] == ["0", "1", "2"]
    assert all(grade.score == 1 for grade in grades)


def test_only_scoring_fields_leave_the_grading_boundary():
    llm = FakeLLMAdapter(['{"score":1,"is_correct":true,"feedback":"回答完整"}'])
    q = dict(
        questionId="private-question",
        questionType="scenario",
        video_id="private-video",
        stem="说明原因",
        scenario="任务条件",
        studentId="private-student",
        progress=75,
        referenceAnswer={"points": ["要点"]},
        _snapshot={"history": "private"},
    )
    [grade] = GradingAdapter(llm).grade([q], [dict(questionId=q["questionId"], answer="要点")])
    assert grade.question_id == "private-question" and grade.score == 1
    assert json.loads(llm.last_messages[1]["content"]) == {
        "question": {
            "stem": "说明原因",
            "scenario": "任务条件",
            "question_type": "scenario",
            "reference_answer": {"points": ["要点"]},
        },
        "answer": "要点",
    }
