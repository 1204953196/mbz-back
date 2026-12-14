"""以预设输出检验波动、稳定错判和无效输出的统计口径。"""

import json

from contexts.exam_grading.evaluate import evaluate, samples
from shared.infrastructure.llm.fake import FakeLLMAdapter


def test_stability_is_not_accuracy():
    rows = samples()
    assert len(rows) == 8
    assert {x["question"]["question_type"] for x in rows} == {"short_answer", "scenario"}

    def reply(score):
        return json.dumps(
            dict(
                score=score,
                is_correct=score == 1,
                feedback="点评",
                dimension_scores=[
                    dict(name=d["name"], max_score=0.5, score=score / 2, reason="依据")
                    for d in rows[0]["question"]["rubric"]
                ],
            )
        )

    llm = FakeLLMAdapter([reply(1), reply(0.5), reply(0), reply(0)])
    result = evaluate(llm, rows[:3], 2)
    assert result["attempts"] == 6
    assert result["invalid"] == 2
    assert result["stable_fraction"] == 1 / 3
    assert result["match_fraction"] == 0.25
    assert result["mean_absolute_error"] == 0.625
    assert result["results"][-1]["scores"] == [None, None]
    assert llm.call_count == 8
    assert llm.calls[0]["messages"] == llm.calls[1]["messages"]
    assert "expected" not in llm.calls[0]["messages"][1]["content"]
