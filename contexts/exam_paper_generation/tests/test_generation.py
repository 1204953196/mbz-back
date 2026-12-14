"""按题型配额出题：不绑定试卷题位，难度只记录分布。"""

import json
from collections import Counter

import pytest
from structlog.testing import capture_logs

from contexts.exam_paper_generation.domain.blueprint import ability_levels, coverage, question_key, stem_key
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter, output_example
from contexts.exam_paper_generation.infrastructure.workflows import _finish
from contexts.exam_paper_generation.sample_model import SampleBatchModel
from contexts.self_practice.domain.ports import QuestionPlan
from shared.common.exception.base import LLMInvalidOutputException, LLMUnavailableException


def item(index: int) -> dict:
    return dict(
        stem=f"题目{index}",
        explanation="解释",
        options=[dict(label=x, text=x) for x in "ABCD"],
        indexes=[0],
        points=["一", "二", "三"],
        scenario="业务背景",
    )


VIDEOS = [dict(videoId=str(i), courseDocument=f"第{i}节课程核心原理。第二个练习考点。") for i in range(4)]


def test_practice_generates_planned_type_counts_and_observed_levels():
    paper = QuestionGenerationAdapter(SampleBatchModel(item)).generate(
        "", QuestionPlan(multi_choice=4, short_answer=2, scenario=1), VIDEOS
    )
    assert Counter(q.question_type for q in paper) == {
        "multi_choice": 4,
        "short_answer": 2,
        "scenario": 1,
    }
    assert all("slot" not in q.teaching for q in paper)
    assert all(q.teaching["observed"] in ("基础", "应用", "综合") for q in paper)


def test_exam_generates_full_type_quota():
    paper = QuestionGenerationAdapter(SampleBatchModel(item)).generate_chapter_exam(
        [dict(videoId="v", title="标题", summary="机制与应用，案例和推导过程")]
    )
    assert Counter(q.question_type for q in paper) == {
        "multi_choice": 20,
        "short_answer": 5,
        "scenario": 1,
    }


def test_one_missing_question_is_allowed_for_practice_and_exam():
    class DropOne(SampleBatchModel):
        def __init__(self, question_for=item):
            super().__init__(question_for)
            self.dropped = False

        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            payload = json.loads(messages[1]["content"])
            if "kind" in payload and payload.get("kind") == "multi_choice":
                if not self.dropped:
                    self.dropped = True
                    data = json.loads(result.content)
                    data["questions"] = data["questions"][:-1]
                    return result.model_copy(update={"content": json.dumps(data)})
                if payload.get("count") == 1:
                    return result.model_copy(update={"content": json.dumps({"questions": []})})
            return result

    practice = QuestionGenerationAdapter(DropOne(item)).generate(
        "", QuestionPlan(multi_choice=4, short_answer=2, scenario=1), VIDEOS
    )
    assert len(practice) == 6
    exam = QuestionGenerationAdapter(DropOne(item)).generate_chapter_exam(
        [dict(videoId="v", title="标题", summary="机制与应用，案例和推导过程")]
    )
    assert Counter(q.question_type for q in exam) == {
        "multi_choice": 19,
        "short_answer": 5,
        "scenario": 1,
    }


def test_missing_essays_do_not_block_publication():
    class DropTwo(SampleBatchModel):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            payload = json.loads(messages[1]["content"])
            if payload.get("kind") == "short_answer":
                data = json.loads(result.content)
                data["questions"] = data["questions"][:-2]
                return result.model_copy(update={"content": json.dumps(data)})
            return result

    paper = QuestionGenerationAdapter(DropTwo(item)).generate(
        "", QuestionPlan(multi_choice=15, short_answer=5, scenario=1), VIDEOS
    )
    assert Counter(q.question_type for q in paper) == {"multi_choice": 15, "short_answer": 3, "scenario": 1}


def test_missing_scenario_is_not_a_gate():
    class DropScenario(SampleBatchModel):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            payload = json.loads(messages[1]["content"])
            if "kind" in payload and payload.get("kind") == "scenario":
                return result.model_copy(update={"content": json.dumps({"questions": []})})
            return result

    adapter = QuestionGenerationAdapter(DropScenario(item))
    paper = adapter.generate("", QuestionPlan(multi_choice=4, short_answer=2, scenario=1), VIDEOS)
    assert len(paper) == 6
    with pytest.raises(LLMInvalidOutputException, match="没有可发放"):
        adapter.generate("", QuestionPlan(scenario=1), VIDEOS)


def test_unknown_difficulty_is_display_only():
    class NoLevel(SampleBatchModel):
        def chat(self, messages, **kwargs):
            result = super().chat(messages, **kwargs)
            data = json.loads(result.content)
            for verdict in data.get("reviews", []):
                verdict.pop("level", None)
            return result.model_copy(update={"content": json.dumps(data)})

    paper = QuestionGenerationAdapter(NoLevel(item)).generate("", QuestionPlan(multi_choice=2), VIDEOS)
    assert [q.teaching["observed"] for q in paper] == ["未知", "未知"]


def test_difficulty_distribution_is_logged_not_gated():
    with capture_logs() as logs:
        QuestionGenerationAdapter(SampleBatchModel(item)).generate(
            "", QuestionPlan(multi_choice=4, short_answer=2, scenario=1), VIDEOS
        )
    acceptance = next(log for log in logs if log["event"] == "paper_acceptance")
    assert acceptance["missing"] == 0
    assert set(acceptance["difficulty"]) <= {"基础", "应用", "综合"}


def test_output_example_has_no_slot_or_target():
    example = output_example("multi_choice", [dict(id="S001-P0001", text="正文")])["questions"][0]
    assert "slot" not in example and "targetId" not in example
    assert example["sourceRefs"] == ["S001-P0001"]


def test_levels_are_a_distribution_not_a_gate():
    levels = ability_levels(15, 5, 1)
    assert len(levels) == 21
    assert set(levels) == {"基础", "应用", "综合"}


def test_coverage_counts_sources_and_observed_levels():
    stats = coverage(
        [dict(video_id="a", question_type="multi_choice", teaching={"observed": "基础"})],
        [("a", "正文"), ("b", "正文")],
    )
    assert stats["sources"] == 2 and stats["covered_sources"] == 1
    assert stats["observed_levels"] == {"基础": 1}


def test_same_stem_with_different_options_is_duplicate():
    first = {
        "question_type": "multi_choice",
        "stem": "在 seq2seq 模型中，编码器的主要作用是什么？",
        "options": [
            {"label": "A", "text": "编码为固定长度上下文向量"},
            {"label": "B", "text": "生成输出序列"},
        ],
        "reference_answer": {"indexes": [0]},
    }
    second = {
        "question_type": "multi_choice",
        "stem": "在 seq2seq 模型中，编码器的主要作用是什么？",
        "options": [
            {"label": "A", "text": "直接生成目标文本"},
            {"label": "B", "text": "编码为固定长度上下文向量"},
        ],
        "reference_answer": {"indexes": [1]},
    }
    assert stem_key(first) == stem_key(second)
    assert question_key(first) != question_key(second)


def test_same_stem_scenario_with_different_background_is_not_duplicate():
    first = {"question_type": "scenario", "stem": "请给出选型建议。", "scenario": "团队 A 的约束"}
    second = {"question_type": "scenario", "stem": "请给出选型建议。", "scenario": "团队 B 的约束"}
    assert stem_key(first) != stem_key(second)


def _accepted_question(stem: str, *, evidence: bool = True, semantic: bool = True) -> dict:
    return {
        "question_type": "multi_choice",
        "video_id": "v1",
        "stem": stem,
        "options": [{"label": "A", "text": "甲"}, {"label": "B", "text": "乙"}],
        "reference_answer": {"indexes": [0]},
        "teaching": {
            "evidence_verified": evidence,
            "source_refs": [{"id": "S1", "video_id": "v1"}] if evidence else [],
            "semantic_verified": semantic,
            "observed": "基础",
        },
        "review_degraded": False,
        "blanks": [],
        "code": None,
        "scenario": None,
        "explanation": "解析",
    }


def _finish_state(accepted: list[dict], *, exam: bool, failures: dict | None = None) -> dict:
    return {
        "accepted": accepted,
        "exam": exam,
        "failures": failures or {},
        "material": [("v1", "正文")],
        "plan": QuestionPlan(multi_choice=len(accepted)).model_dump(),
        "code_planned": False,
    }


def test_finish_issues_degraded_practice_instead_of_failing_whole_paper():
    state = _finish_state(
        [
            _accepted_question("有效题"),
            _accepted_question("缺证据题", evidence=False),
        ],
        exam=False,
    )
    result = _finish(state)
    flags = {question["stem"]: question["review_degraded"] for question in result["final_questions"]}
    assert flags == {"有效题": False, "缺证据题": True}


def test_finish_exam_review_outage_without_verified_still_fails():
    state = _finish_state(
        [_accepted_question("未语义核题", semantic=False)],
        exam=True,
        failures={"review_unavailable": 1},
    )
    with pytest.raises(LLMUnavailableException):
        _finish(state)


def test_finish_exam_keeps_verified_and_degrades_incomplete_question():
    state = _finish_state(
        [
            _accepted_question("有效题", semantic=True),
            _accepted_question("未语义核题", semantic=False),
        ],
        exam=True,
        failures={"review_unavailable": 1},
    )
    result = _finish(state)
    flags = {question["stem"]: question["review_degraded"] for question in result["final_questions"]}
    assert flags == {"有效题": False, "未语义核题": True}
