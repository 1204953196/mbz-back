"""练习与考试的确定性业务规则。"""

from decimal import ROUND_HALF_UP, Decimal

DAILY_LIMITS = {"practice": 2, "chapter_exam": 1}


def percentage(scores: list[float], question_count: int) -> float:
    """按实际题量换算为百分制，结果取 0.5 分粒度。未答题保留在分母。"""
    if question_count <= 0:
        return 0.0
    points = sum((Decimal(str(score)) for score in scores), Decimal(0))
    half_points = (points * 200 / question_count).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return float(half_points / 2)
