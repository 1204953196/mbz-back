import json
import sys

import pytest

from contexts.exam_paper_generation.infrastructure.workflows import GeneratedQuestion
from contexts.self_practice.teacher_review import export_review, main, summarize


def test_blind_review(tmp_path, monkeypatch, capsys):
    path = tmp_path / "review"
    paper = [
        GeneratedQuestion(
            question_type="multi_choice",
            options=[{"label": "A", "text": "选项"}],
            blanks=[],
            stem=f"问题{i}",
            video_id="private-id",
            explanation="解析",
            reference_answer={"indexes": [0]},
            teaching=dict(slot=i, focus="考点", level="综合", observed="应用", confirmed=True),
            review_degraded=i == 1,
        )
        for i in range(2)
    ]
    export_review(paper, path)
    with pytest.raises(FileExistsError):
        export_review(paper, path)

    def read(file):
        return json.loads((path / file).read_text("utf8"))

    key = read("private.json")
    form = read("feedback.json")
    public = str(read("questions.json")) + str(form)
    assert not any(x in public for x in ("private-id", "综合", "应用", "confirmed", "degraded"))
    for row in form:
        row.update(level="基础", focus_ok=True, decision="通过")
    for bad in [
        form[:1],
        form[:1] * 2,
        [form[0], dict(form[1], item_id="wrong")],
        [form[0], dict(form[1], decision="修改")],
        [form[0], dict(form[1], focus_ok=1)],
        [form[0], dict(form[1], duplicate_of=1)],
        [form[0], dict(form[1], focus_ok=False)],
    ]:
        with pytest.raises(ValueError):
            summarize(key, bad)
    form[1].update(decision="拒绝", note="同义改写", duplicate_of=0)
    (path / "feedback.json").write_text(json.dumps(form[::-1]), "utf8")
    monkeypatch.setattr(sys, "argv", ["teacher_review", str(path)])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["decisions"] == {"通过": 1, "拒绝": 1}
    assert "人机分级不同" in result["issues"][0]["flags"]
    assert "审核降级" in result["issues"][1]["flags"]
