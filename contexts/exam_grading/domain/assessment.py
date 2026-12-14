"""逐项验证判分依据与总分，拒绝将布尔值、字符串或非有限数作为分数。"""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Weight(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, extra="forbid")
    name: Text
    max_score: float = Field(gt=0, le=1)


class StoredDimension(Weight):
    # 旧卷可能带有额外的教学元数据，保持与原快照兼容。
    model_config = ConfigDict(extra="ignore")
    condition: Text
    knowledge: Text
    common_error: Text
    equivalent: Text


class DimensionScore(Weight):
    score: float = Field(ge=0, le=1)
    reason: Text


class RubricError(ValueError):
    """仅携带可用于日志和纠错的字段路径与固定错误码。"""

    def __init__(self, field: str, code: str):
        self.field = field
        self.code = code
        super().__init__(code)


def _tier(total: Decimal) -> float:
    """按未命中、部分命中和全部命中映射公布档位，保留原始分项。"""
    if not 0 <= total <= 1:
        raise RubricError("dimension_scores", "invalid_total")
    return float(total) if total in (0, 1) else 0.5


class Assessment(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, extra="forbid")
    score: float
    is_correct: bool
    feedback: Text
    dimension_scores: list[DimensionScore] | None = None

    @field_validator("score")
    @classmethod
    def valid_tier(cls, value: float) -> float:
        if value not in (0, 0.5, 1):
            raise ValueError("invalid_tier")
        return value

    @field_validator("is_correct")
    @classmethod
    def valid_correctness(cls, value: bool, info: ValidationInfo) -> bool:
        if "score" in info.data and value != (info.data["score"] == 1):
            raise ValueError("inconsistent_correctness")
        return value

    def check_rubric(self, rubric: list[dict] | None, *, derived: bool = False) -> Decimal | None:
        if rubric is None and self.dimension_scores is None:
            return
        if not isinstance(rubric, list) or len(rubric) < 2 or not self.dimension_scores:
            raise RubricError("dimension_scores", "missing_or_unexpected_dimensions")
        expected = {}
        for item in rubric:
            dimension = StoredDimension.model_validate(item)
            expected[dimension.name] = dimension.max_score
        if len(expected) != len(rubric) or sum(Decimal(str(v)) for v in expected.values()) != 1:
            raise RubricError("rubric", "invalid_stored_weights")
        total = Decimal(0)
        for index, mark in enumerate(self.dimension_scores):
            prefix = f"dimension_scores[{index}]"
            maximum = expected.pop(mark.name, None)
            if maximum is None:
                raise RubricError(prefix + ".name", "unknown_or_duplicate_dimension")
            if maximum != mark.max_score:
                raise RubricError(prefix + ".max_score", "weight_mismatch")
            if mark.score > maximum:
                raise RubricError(prefix + ".score", "above_dimension_limit")
            total += Decimal(str(mark.score))
        if expected:
            raise RubricError("dimension_scores", "missing_dimension")
        # 模型显式给出的总分仍须与分项严格一致，只有服务端推导的档位允许不同。
        if (_tier(total) if derived else total) != Decimal(str(self.score)):
            raise RubricError("score", "dimension_sum_mismatch")
        by_name = {mark.name: mark for mark in self.dimension_scores}
        self.dimension_scores = [by_name[row["name"].strip()] for row in rubric]
        return total


class DimensionMarks(BaseModel):
    """只由模型给出逐维得分和依据，服务器计算总评，绝不取整或补分。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    dimension_scores: list[DimensionScore] = Field(min_length=2)
    feedback: Text

    def assess(self) -> Assessment:
        total = sum(Decimal(str(mark.score)) for mark in self.dimension_scores)
        return Assessment(score=_tier(total), is_correct=total == 1, **self.model_dump())


def uses_equal_pair(rubric: list[dict] | None) -> bool:
    return (
        isinstance(rubric, list)
        and len(rubric) == 2
        and all(isinstance(row, dict) and row.get("max_score") == 0.5 for row in rubric)
    )


class PairDecision(BaseModel):
    """仅适用于两个等权维度。模型判断命中情况，服务器根据保存的量规计分。"""

    model_config = ConfigDict(strict=True, extra="forbid")
    decision: Literal["both", "first", "second", "partial_both", "neither"]
    first_reason: Text
    second_reason: Text
    feedback: Text

    def assess(self, rubric: list[dict]) -> Assessment:
        if not uses_equal_pair(rubric):
            raise ValueError("Incompatible grading rubric")
        factors = {
            "both": (1, 1),
            "first": (1, 0),
            "second": (0, 1),
            "partial_both": (0.5, 0.5),
            "neither": (0, 0),
        }
        dimensions = []
        for row, factor, reason in zip(
            rubric, factors[self.decision], (self.first_reason, self.second_reason), strict=True
        ):
            dimension = StoredDimension.model_validate(row)
            dimensions.append(
                DimensionScore(
                    name=dimension.name,
                    max_score=dimension.max_score,
                    score=dimension.max_score * factor,
                    reason=reason,
                )
            )
        total = sum(d.score for d in dimensions)
        return Assessment(
            score=total, is_correct=total == 1, feedback=self.feedback, dimension_scores=dimensions
        )
