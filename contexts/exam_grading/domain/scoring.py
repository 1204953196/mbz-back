"""客观题的确定性判分规则。"""


def grade_choice(answer: object, expected: list[int]) -> bool:
    """比较选项下标的集合，选项顺序无关，漏选或多选均判错。"""
    # 布尔值在 Python 中是整数子类，选项下标必须是实际整数。
    return (
        isinstance(answer, list)
        and bool(expected)
        and all(type(value) is int and value >= 0 for value in answer)
        and set(answer) == set(expected)
    )


def grade_code(answer: object, expected: list[str]) -> bool:
    """按空位顺序匹配参考答案，归一化空白并保留大小写差异。"""
    if not isinstance(answer, list) or not expected or len(answer) != len(expected):
        return False
    return all(
        isinstance(value, str) and " ".join(value.split()) == " ".join(reference.split())
        for value, reference in zip(answer, expected, strict=True)
    )
