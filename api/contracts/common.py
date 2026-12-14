"""通用契约模型：分页、题目、判分结果。"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

T = TypeVar("T")


class ContractModel(BaseModel):
    """契约模型基类：camelCase 输出，允许按字段名构造。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class PageResult(ContractModel, Generic[T]):
    """统一分页返回体（01 文档 §5.4）。"""

    items: list[T] = []
    total: int = 0
    page: int = 1
    page_size: int = 20


class QuestionOption(ContractModel):
    """选择题选项。"""

    label: str
    text: str


class ReferenceAnswer(ContractModel):
    """参考答案：多选 indexes / 代码填空 values / 主观题 points。"""

    indexes: list[int] | None = None
    values: list[str] | None = None
    points: list[str] | None = None


class QuestionDTO(ContractModel):
    """对外题目结构（02 文档 §6.3 / §6.4）。"""

    question_id: str
    question_type: str
    video_id: str | None = None
    stem: str
    options: list[QuestionOption] | None = None
    code: str | None = None
    blanks: list[str] | None = None
    scenario: str | None = None
    reference_answer: ReferenceAnswer = ReferenceAnswer()
    explanation: str = ""
    difficulty: str | None = None


class GradeResultDTO(ContractModel):
    """判分结果。"""

    question_id: str
    is_correct: bool
    score: float
    feedback: str = ""
    reference: str = ""
    explanation: str | None = None
    error_code: str | None = None


class ErrorData(ContractModel):
    """错误附加数据。"""

    detail: Any = None
