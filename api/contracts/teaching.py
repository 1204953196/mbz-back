"""teaching 域契约：POST /api/v1/teaching/ask（组员3 实现）。"""

from __future__ import annotations

from api.contracts.common import ContractModel


class SourceRef(ContractModel):
    """溯源片段。"""

    chapter_id: str
    title: str
    heading_path: str
    text: str
    score: float


class TeachingAskRequest(ContractModel):
    """答疑请求。"""

    conversation_id: str
    student_id: str
    message: str


class TeachingAskResponse(ContractModel):
    """答疑响应；检索置信度不足时 answered=false 且 sources 为空。"""

    answer: str
    sources: list[SourceRef] = []
    answered: bool = True
