"""冻结的 API 契约模型（02 文档 §6，D1 冻结产物，组长维护）。

Pydantic 模型统一用 alias_generator=to_camel 输出 camelCase，
禁止在业务代码里手写两套字段名。
"""

from api.contracts.analytics import AnalyticsBoardResponse, MasteryTrendPoint, StudentProfile, WeakPoint
from api.contracts.common import (
    GradeResultDTO,
    PageResult,
    QuestionDTO,
    QuestionOption,
    ReferenceAnswer,
)
from api.contracts.practice import (
    AvailableVideo,
    AvailableVideosResponse,
    ChapterExamRequest,
    PracticeAnswerInput,
    PracticeDetailResponse,
    PracticeHistoryItem,
    PracticeHistoryResponse,
    PracticeStartRequest,
    PracticeStartResponse,
    PracticeSubmitRequest,
    PracticeSubmitResponse,
)
from api.contracts.sales import SalesChatRequest, SalesChatResponse, SalesContext, SalesSubject
from api.contracts.teaching import SourceRef, TeachingAskRequest, TeachingAskResponse

__all__ = [
    "AnalyticsBoardResponse",
    "AvailableVideo",
    "AvailableVideosResponse",
    "ChapterExamRequest",
    "GradeResultDTO",
    "MasteryTrendPoint",
    "PageResult",
    "PracticeAnswerInput",
    "PracticeDetailResponse",
    "PracticeHistoryItem",
    "PracticeHistoryResponse",
    "PracticeStartRequest",
    "PracticeStartResponse",
    "PracticeSubmitRequest",
    "PracticeSubmitResponse",
    "QuestionDTO",
    "QuestionOption",
    "ReferenceAnswer",
    "SalesChatRequest",
    "SalesChatResponse",
    "SalesContext",
    "SalesSubject",
    "SourceRef",
    "StudentProfile",
    "TeachingAskRequest",
    "TeachingAskResponse",
    "WeakPoint",
]
