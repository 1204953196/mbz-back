"""复核同一自然作答的重复判分。默认只检查样本，显式 --live 才请求模型。"""

import argparse
import json
from pathlib import Path

from contexts.exam_grading.domain.assessment import StoredDimension
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.port import LLMPort

CASES = Path(__file__).with_name("quality_cases.json")


def samples(path: Path = CASES) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    identifiers = set()
    for case in data["cases"]:
        question = case["question"]
        dimensions = [StoredDimension.model_validate(d) for d in question["rubric"]]
        if (
            question["question_type"] not in ("short_answer", "scenario")
            or len({d.name for d in dimensions}) != len(dimensions)
            or len(dimensions) < 2
            or sum(d.max_score for d in dimensions) != 1
        ):
            raise ValueError("请核对题型与评分维度")
        for item in case["answers"]:
            if (
                item["id"] in identifiers
                or not item["answer"].strip()
                or type(item["expected"]) not in (float, int)
                or item["expected"] not in (0, 0.5, 1)
            ):
                raise ValueError("请核对样本编号、作答与参考分")
            identifiers.add(item["id"])
            rows.append({**item, "question": question})
    if not rows:
        raise ValueError("缺少可用样本")
    return rows


def evaluate(llm: LLMPort, rows: list[dict], repeats: int = 3) -> dict:
    if not rows or not 2 <= repeats <= 10:
        raise ValueError("需要非空样本，每份作答重复 2 到 10 次")
    grader = GradingAdapter(llm)
    results = []
    errors = []
    stable = 0
    for row in rows:
        question = row["question"]
        answer = dict(question_id=question["question_id"], answer=row["answer"])
        scores = []
        for _ in range(repeats):
            # 每轮使用独立执行标识，避免命中上次判题的图状态。
            grade = grader.grade([question], [answer])[0]
            scores.append(None if grade.error_code else grade.score)
            if not grade.error_code:
                errors.append(abs(grade.score - row["expected"]))
        consistent = None not in scores and len(set(scores)) == 1
        stable += int(consistent)
        results.append(dict(id=row["id"], expected=row["expected"], scores=scores, stable=consistent))
    return dict(
        attempts=len(rows) * repeats,
        invalid=len(rows) * repeats - len(errors),
        stable_fraction=stable / len(rows),
        match_fraction=errors.count(0) / len(errors) if errors else None,
        mean_absolute_error=sum(errors) / len(errors) if errors else None,
        results=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="使用配置的 DeepSeek，可能产生费用")
    parser.add_argument("--repeats", type=int, choices=range(2, 11), default=3)
    args = parser.parse_args()
    rows = samples()
    if not args.live:
        print(f"样本 {len(rows)} 份，待教师复核。仅检查格式，未请求模型。")
        return
    from shared.infrastructure.config import get_settings

    settings = get_settings()
    if settings.llm_provider != "deepseek":
        parser.error("真实评测需要配置 DeepSeek")
    result = evaluate(get_llm(settings), rows, args.repeats)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
