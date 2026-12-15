"""题型数量、难度建议和覆盖统计。不分配试卷题位。"""

import re
from collections import Counter
from itertools import pairwise
from unicodedata import normalize


def _text(value: str) -> str:
    """归一化排版，保留大小写、运算符和单词边界。"""
    return " ".join(normalize("NFC", value).split())


def stem_key(question: dict) -> tuple:
    """同一试卷内禁止复用题干，场景和代码也是题面的一部分。"""
    kind = question["question_type"]
    stem = _text(question["stem"]).rstrip("。？?").rstrip()
    if kind == "scenario":
        return kind, stem, _text(question.get("scenario") or "")
    if kind == "code_fill":
        code = (question.get("code") or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        return kind, stem, code
    return kind, stem


def _choice_features(question: dict) -> tuple | None:
    """只对有实质题干和单个正确项的选择题做近似判断。"""
    if question["question_type"] != "multi_choice":
        return None
    indexes = question["reference_answer"]["indexes"]
    stem = stem_key(question)[1]
    if len(indexes) != 1 or len(stem) < 24:
        return None
    answer = _text(question["options"][indexes[0]]["text"])
    # 数字、标识符、运算符或否定条件改变时，即使其余文字高度相似也应保留。
    conditions = Counter(re.findall(r"[A-Za-z_0-9+*/=<>!≤≥≠-]+|[不无非未]|之前|之后", stem))
    pairs = set(pairwise(stem))
    phrases = {answer[i : i + 4] for i in range(len(answer) - 3)}
    return conditions, pairs, phrases


def rephrased_choice(question: dict, accepted: list[dict]) -> bool:
    """题干双字片段的 Dice 相似度至少 75%，并且正确项也共享多个四字片段。"""
    features = _choice_features(question)
    if features is None:
        return False
    conditions, pairs, phrases = features
    for other in accepted:
        prior = _choice_features(other)
        if prior is None or prior[0] != conditions:
            continue
        _, previous, evidence = prior
        similarity = 2 * len(pairs & previous) / (len(pairs) + len(previous))
        if similarity >= 0.75 and len(phrases & evidence) >= 2:
            return True
    return False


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
