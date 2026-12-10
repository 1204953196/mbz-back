"""营销领域 HTTP 路由，交由团队入口统一挂载和处理异常。"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends

from api.contracts.sales import SalesChatRequest
from contexts.sales_assistant.application.chat import SalesChat
from contexts.sales_assistant.interface.dependencies import get_sales_chat
from contexts.sales_assistant.interface.schemas import SalesChatEnvelope, to_response, to_turn
from shared.infrastructure.web.response import ok

router = APIRouter(tags=["sales"])


@router.post("/chat", summary="售前咨询", response_model=SalesChatEnvelope, response_model_exclude_unset=True)
def chat(request: SalesChatRequest, service: Annotated[SalesChat, Depends(get_sales_chat)]) -> dict[str, Any]:
    result = service.chat(to_turn(request))
    data = to_response(result).model_dump(by_alias=True, exclude_unset=True)
    return ok(data).to_payload()
