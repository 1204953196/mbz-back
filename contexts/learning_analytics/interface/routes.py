"""学情分析 HTTP 入口。"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path

from contexts.learning_analytics.application.get_analytics import GetAnalytics
from contexts.learning_analytics.interface.dependencies import get_service
from contexts.learning_analytics.interface.schemas import AnalyticsEnvelope, to_dto
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["analytics"])


@router.get(
    "/student/{studentId}",
    summary="学情看板",
    response_model=AnalyticsEnvelope,
)
def board(
    service: Annotated[GetAnalytics, Depends(get_service)],
    student_id: str = Path(alias="studentId"),
) -> dict[str, Any]:
    """按学生 ID 返回画像、掌握度趋势和薄弱点。

    业务异常由全局 AppException 处理器负责转换；路由本身不写 try/except，
    也不直接访问数据库或 LLM。所有数据经过统一 ok() 包裹后返回。
    """
    data = to_dto(service.run(student_id)).model_dump(by_alias=True)
    return ok(data).to_payload()
