"""将 FAQ 或留资分支的执行结果映射到 02 §6.4 的响应。"""

from collections.abc import Callable

from api.contracts.sales import SalesChatRequest, SalesChatResponse
from contexts.sales_assistant.application.chat import ChatReply
from contexts.sales_assistant.application.support_turn import SupportTurn
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.interface.schemas import to_response
from shared.common.exception.base import BadRequestException


def support_response(
    request: SalesChatRequest, state: DirectionState, *,
    faq: Callable[[SupportTurn, DirectionState], str],
    capture: Callable[[SupportTurn, DirectionState], tuple[str, str | None]],
) -> SalesChatResponse:
    lead_id = None
    if state.intent == SalesIntent.LEAD_CAPTURE:
        reply, lead_id = capture(request, state)
    elif state.intent in (SalesIntent.ENROLLMENT_FAQ, SalesIntent.STUDY_FAQ):
        reply = faq(request, state)
    else:
        raise BadRequestException("此分支仅处理 FAQ 与留资")
    return to_response(ChatReply(request.conversation_id, reply, state, lead_id=lead_id))
