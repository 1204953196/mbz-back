"""analytics 域路由（组员4 实现，组长聚合）。

冻结契约：GET /api/v1/analytics/student/{studentId}
"""

from __future__ import annotations

from fastapi import APIRouter

from api.contracts.analytics import AnalyticsBoardResponse
from shared.common.exception.base import InternalErrorException

router = APIRouter(tags=["analytics"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员4（learning_analytics）"


@router.get("/student/{student_id}", summary="学情看板", response_model=None)
def student_board(student_id: str) -> dict:
    """学情看板 —— 待组员4 实现。"""
    raise InternalErrorException(f"学情看板接口由{OWNER}实现，尚未接入（D1 骨架占位）")
