"""sales 域路由（组员2 实现，组长聚合）。

冻结契约：POST /api/v1/sales/chat
D1 骨架阶段本文件只保留契约模型与占位实现，组员2 提交正式实现后由组长聚合。
"""

from __future__ import annotations

from fastapi import APIRouter

from api.contracts.sales import SalesChatRequest, SalesChatResponse
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["sales"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员2（sales_assistant）"


@router.post("/chat", summary="售前咨询", response_model=None)
def chat(request: SalesChatRequest) -> dict:
    """售前咨询主入口 —— 待组员2 实现。"""
    raise InternalErrorException(f"售前咨询接口由{OWNER}实现，尚未接入（D1 骨架占位）")
