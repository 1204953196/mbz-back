"""模型草稿的严格校验。领域层不依赖模型服务或跨域 DTO。"""

import re
import unicodedata
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Index = Annotated[int, Field(ge=0, le=3)]


def normalized(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().rstrip("。？！.!?")


class Draft(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    stem: Text
    explanation: Text


class Option(BaseModel):
    model_config = ConfigDict(strict=True)
    label: Text
    text: Text


class Choice(Draft):
    options: list[Option] = Field(min_length=4, max_length=4)
    indexes: list[Index] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        for values in ([option.label for option in self.options], [option.text for option in self.options]):
            keys = {normalized(value) for value in values}
            if len(keys) != 4 or "" in keys:
                raise ValueError("Invalid options")
        if len(set(self.indexes)) != len(self.indexes):
            raise ValueError("Duplicate indexes")
        return self


class Dimension(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    name: Text
    max_score: float = Field(gt=0, le=1)
    condition: Text
    knowledge: Text
    common_error: Text
    equivalent: Text


class Subjective(Draft):
    points: list[Text] = Field(min_length=1)
    rubric: list[Dimension] = Field(min_length=2)

    @model_validator(mode="after")
    def validate_dimensions(self) -> Self:
        if len({normalized(point) for point in self.points}) != len(self.points):
            raise ValueError("Duplicate points")
        if len({normalized(d.name) for d in self.rubric}) != len(self.rubric):
            raise ValueError("Duplicate rubric dimensions")
        if sum(Decimal(str(d.max_score)) for d in self.rubric) != 1:
            raise ValueError("Incorrect rubric total")
        return self


class Essay(Subjective):
    points: list[Text] = Field(min_length=3, max_length=5)


class Scenario(Subjective):
    scenario: Text


class CodeFill(Draft):
    """代码、空位和答案全由源代码派生，拒绝采用模型建议的填充值。"""


SCHEMAS = {"multi_choice": Choice, "short_answer": Essay, "scenario": Scenario, "code_fill": CodeFill}
