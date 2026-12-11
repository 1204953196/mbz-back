"""Verify source attribution and question counts through the frozen port."""

import json
from collections import Counter
from threading import Barrier, Lock

import pytest
from structlog.testing import capture_logs

from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.sample_model import SampleBatchModel
from contexts.self_practice.domain.ports import QuestionPlan
from shared.infrastructure.llm.fake import FakeLLMAdapter

TEXT = {"stem": "Question", "explanation": "Explanation"}
CHOICE = json.dumps(
    {
        **TEXT,
        "options": [{"label": letter, "text": letter} for letter in "ABCD"],
        "indexes": [0, 2],
    }
)
SHORT = json.dumps({**TEXT, "points": ["First", "Second", "Third"]})
SCENARIO = json.dumps({**TEXT, "scenario": "A role with a goal and constraints", "points": ["Solution"]})


@pytest.mark.parametrize(
    ("length", "counts"), [(1499, (10, 3)), (1500, (12, 4)), (4000, (12, 4)), (4001, (15, 5))]
)
def test_practice_count_boundaries(length, counts):
    plan = QuestionGenerationAdapter(FakeLLMAdapter()).plan_counts(length)
    assert (plan.multi_choice, plan.short_answer) == counts


def test_missing_per_source_text_stops_before_model():
    llm = FakeLLMAdapter()
    adapter = QuestionGenerationAdapter(llm)
    assert (
        adapter.generate("combined", QuestionPlan(multi_choice=1), [{"videoId": "1"}, {"videoId": "2"}]) == []
    )
    assert llm.call_count == 0


def test_bad_question_is_retried_and_does_not_break_the_next_source():
    llm = SampleBatchModel(
        lambda slot: {**json.loads(CHOICE), "question_type": "scenario"} if slot == 0 else json.loads(CHOICE)
    )
    adapter = QuestionGenerationAdapter(llm)
    # 首条素材连续两次失败后仍保留第二条素材的题目，并记录实际缺题数。
    with capture_logs() as logs:
        questions = adapter.generate(
            "combined",
            QuestionPlan(multi_choice=2),
            [
                {"videoId": "2038618714734256130", "courseDocument": "First source"},
                {"videoId": "2038618714734256131", "courseDocument": "Second source"},
            ],
        )
    assert [question.video_id for question in questions] == ["2038618714734256131"]
    assert llm.call_count == 3
    assert all(call["response_format"] == "json_object" for call in llm.calls)
    assert [entry["event"] for entry in logs] == ["llm_parse_failed", "question_shortfall"]
    assert (logs[-1]["planned"], logs[-1]["actual"]) == (2, 1)


@pytest.mark.parametrize("lines", [14, 15])
def test_exam_count_and_code_reconstruction(lines):
    # The reference is derived from the source, even when the model proposes an incorrect value.
    original = "\n".join(["original = 1"] * lines)
    fence = chr(96) * 3
    summary = f"Core concept\n{fence}python\n{original}\n{fence}"
    items = [CHOICE] * 20 + [SHORT] * 5 + [SCENARIO, json.dumps({**TEXT, "values": ["wrong"]})]
    llm = SampleBatchModel(lambda slot: {**json.loads(items[slot]), "stem": f"题目 {slot}."})
    questions = QuestionGenerationAdapter(llm).generate_chapter_exam(
        [
            {"videoId": "missing", "title": "Not material", "summary": " "},
            {"videoId": "source", "title": "Material", "summary": summary},
        ]
    )
    counts = Counter(question.question_type for question in questions)
    assert counts == {
        "multi_choice": 20,
        "short_answer": 5,
        "scenario": 1,
        **({"code_fill": 1} if lines == 15 else {}),
    }
    assert {question.video_id for question in questions} == {"source"}
    assert llm.call_count == (7 if lines == 15 else 6)
    if lines == 15:
        question = questions[-1]
        assert question.code.replace("___(1)___", question.reference_answer["values"][0]) == original


def test_batch_deduplicates_and_requests_only_missing_slot():
    """同批重复题只保留首题，其余题位在第二轮补齐。"""

    class DuplicateFirstBatch(SampleBatchModel):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            request = json.loads(messages[-1]["content"])
            if request["avoid"]:
                return result
            data = json.loads(result.content)
            data["questions"][1]["stem"] = "题目 ０？"
            return result.model_copy(update={"content": json.dumps(data)})

    model = DuplicateFirstBatch(lambda slot: {**json.loads(CHOICE), "stem": f"题目 {slot}"})
    adapter = QuestionGenerationAdapter(model)
    questions = adapter.generate(
        "素材",
        QuestionPlan(multi_choice=2),
        [{"videoId": "source", "courseDocument": "素材"}],
    )
    assert [question.stem for question in questions] == ["题目 0", "题目 1"]
    requests = [json.loads(call["messages"][1]["content"]) for call in model.calls]
    assert [(request["slots"], request["avoid"]) for request in requests] == [
        ([0, 1], []),
        ([1], ["题目 0"]),
    ]


def test_first_three_batches_run_concurrently_and_preserve_order():
    """前三个批次必须同时进入模型，合卷仍按题位排序。"""
    barrier = Barrier(3, timeout=3)
    lock = Lock()
    slots_seen = []

    class ParallelModel(SampleBatchModel):
        def chat(self, messages, **kwargs):
            slots = json.loads(messages[-1]["content"])["slots"]
            with lock:
                slots_seen.append(slots)
                first_wave = len(slots_seen) <= 3
            if first_wave:
                barrier.wait()
            return super().chat(messages, **kwargs)

    model = ParallelModel(lambda slot: {**json.loads(CHOICE), "stem": f"题目 {slot}"})
    questions = QuestionGenerationAdapter(model).generate(
        "素材",
        QuestionPlan(multi_choice=20),
        [{"videoId": "source", "courseDocument": "素材"}],
    )
    assert [question.stem for question in questions] == [f"题目 {i}" for i in range(20)]
    assert sorted(slots_seen) == [list(range(i, i + 5)) for i in range(0, 20, 5)]
