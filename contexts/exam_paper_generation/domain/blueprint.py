"""题型数量、难度建议和覆盖统计。不分配试卷题位。"""

from collections import Counter
from unicodedata import normalize


def _text(value: str) -> str:
    """归一化排版，保留大小写、运算符和单词边界。"""
    return " ".join(normalize("NFC", value).split())


def stem_key(question: dict) -> tuple:
    """同一试卷内禁止复用题干；同一知识点必须换问法。"""
    kind = question["question_type"]
    stem = _text(question["stem"]).rstrip("。？?").rstrip()
    if kind == "scenario":
        return kind, stem, _text(question.get("scenario") or "")
    if kind == "code_fill":
        code = (question.get("code") or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        return kind, stem, code
    return kind, stem


def question_key(question: dict) -> tuple:
    """仅用于本卷内已校验的题目。来源、解析、难度不构成新题。"""
    kind = question["question_type"]
    stem = _text(question["stem"]).rstrip("。？?").rstrip()
    scenario = _text(question.get("scenario") or "")
    code = (question.get("code") or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    reference = question["reference_answer"]
    if kind == "multi_choice":
        # 将正误绑定到选项内容，重排选项并同步更新答案下标仍是同一道题。
        correct = set(reference["indexes"])
        answer = tuple(
            sorted(
                (_text(option["text"]), index in correct) for index, option in enumerate(question["options"])
            )
        )
    elif kind == "code_fill":
        # 挖空位置和答案次序有意义，保留代码缩进和大小写。
        answer = tuple(reference["values"])
    else:
        answer = tuple(sorted(_text(point) for point in reference["points"]))
    return kind, stem, scenario, code, answer


def ability_levels(choices: int, essays: int, scenarios: int) -> tuple[str, ...]:
    """按整卷给出难度建议；以论述题承接综合层次，不绑定具体题目。"""
    cycle = ("基础", "应用", "基础", "综合", "应用")
    levels = [cycle[i % len(cycle)] for i in range(choices)]
    advanced = [i for i, level in enumerate(levels) if level == "综合"]
    moved = min(len(advanced), essays)
    for index in advanced[:moved]:
        levels[index] = "应用"
    return tuple(levels + ["应用"] * (essays - moved) + ["综合"] * (moved + scenarios))


def coverage(questions: list[dict], material: list) -> dict:
    """记录来源覆盖和实际难度分布，作为展示与诊断，不作为发卷条件。"""
    sources = {vid for vid, _ in material}
    used = {q["video_id"] for q in questions}
    used.update(r["video_id"] for q in questions for r in q.get("teaching", {}).get("source_refs", []))
    plans = [q.get("teaching") or {} for q in questions]
    return dict(
        sources=len(sources),
        covered_sources=len(used & sources),
        observed_levels=dict(Counter(p.get("observed", "未知") for p in plans)),
        accepted_by_kind={
            kind: len([q for q in questions if q.get("question_type") == kind])
            for kind in sorted({q.get("question_type") for q in questions if q.get("question_type")})
        },
    )
