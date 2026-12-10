"""teaching 域路由（组员3 实现，组长聚合）。

冻结契约：POST /api/v1/teaching/ask
"""

from __future__ import annotations

from fastapi import APIRouter

from api.contracts.teaching import TeachingAskRequest, TeachingAskResponse
from shared.common.exception.base import InternalErrorException

router = APIRouter(tags=["teaching"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员3（teaching_assistant）"


@router.post("/ask", summary="课件答疑", response_model=None)
def ask(request: TeachingAskRequest) -> dict:
    """答疑 —— 待组员3 实现。"""
    raise InternalErrorException(f"答疑接口由{OWNER}实现，尚未接入（D1 骨架占位）")
