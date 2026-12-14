"""离线教师复核。只向教师提供题目包，自动评级留在本地。"""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    item_id: str
    slot: int = Field(ge=0)
    level: Literal["基础", "应用", "综合"]
    focus_ok: bool
    decision: Literal["通过", "修改", "拒绝"]
    note: str = Field(max_length=1000)
    duplicate_of: int | None = None


def _save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def export_review(paper, directory: Path):
    """使用新目录，避免覆盖教师已有反馈。"""
    items, key, form = [], [], []
    for slot, q in enumerate(paper):
        plan = q.teaching
        items.append(
            dict(
                slot=slot,
                focus=plan.get("focus") or [ref["evidence"] for ref in plan.get("source_refs", [])],
                rubric=q.rubric,
                **q.model_dump(
                    include={
                        "stem",
                        "question_type",
                        "options",
                        "scenario",
                        "code",
                        "reference_answer",
                        "explanation",
                    }
                ),
            )
        )
        item_id = sha256(json.dumps(items[-1], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        key.append(
            dict(
                item_id=item_id,
                slot=slot,
                target=plan.get("level"),
                observed=plan.get("observed"),
                confirmed=plan.get("confirmed"),
                degraded=q.review_degraded,
            )
        )
        form.append(
            dict(
                item_id=item_id,
                slot=slot,
                level=None,
                focus_ok=None,
                decision=None,
                note="",
                duplicate_of=None,
            )
        )
    if not items or len({i["slot"] for i in items}) != len(items):
        raise ValueError("试卷为空或题号重复")
    directory.mkdir()
    _save(directory / "questions.json", items)
    _save(directory / "private.json", key)
    _save(directory / "feedback.json", form)


def summarize(key, feedback):
    if not isinstance(feedback, list):
        raise ValueError("反馈必须为数组")
    rows = [Feedback.model_validate(item) for item in feedback]
    answers = {row.slot: row for row in rows}
    if (
        not key
        or len(answers) != len(rows)
        or len(key) != len(rows)
        or set(answers) != {k["slot"] for k in key}
    ):
        raise ValueError("反馈题号有遗漏、重复或超出范围")
    issues = []
    for item in key:
        row = answers[item["slot"]]
        if row.item_id != item["item_id"]:
            raise ValueError("反馈与原题不匹配")
        if row.duplicate_of is not None and (row.duplicate_of not in answers or row.duplicate_of >= row.slot):
            raise ValueError("重复题必须引用之前的有效题号")
        if row.decision == "通过" and (not row.focus_ok or row.duplicate_of is not None):
            raise ValueError("偏题或重复不能标记通过")
        if row.decision != "通过" and not row.note.strip():
            raise ValueError("请填写修改或拒绝理由")
        flags = []
        if item["target"] and row.level != item["target"]:
            flags.append("与目标层次不同")
        if item["degraded"]:
            flags.append("审核降级")
        else:
            if row.level != item["observed"]:
                flags.append("人机分级不同")
            if item["confirmed"] is not None and row.focus_ok != item["confirmed"]:
                flags.append("人机考点判断不同")
        if flags or row.decision != "通过":
            issues.append(
                dict(**row.model_dump(), flags=flags, target=item["target"], observed=item["observed"])
            )
    return dict(
        decisions=dict(Counter(r.decision for r in rows)),
        levels=dict(Counter(r.level for r in rows)),
        issues=issues,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()

    def read(name):
        return json.loads((args.directory / name).read_text("utf-8-sig"))

    print(json.dumps(summarize(read("private.json"), read("feedback.json")), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
