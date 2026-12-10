"""将 FAQ 或留资分支的执行结果映射到 02 §6.4 的响应。"""

from collections.abc import Callable

from api.contracts.sales import SalesChatRequest, SalesChatResponse, SalesSubject
from contexts.sales_assistant.application.support_turn import SupportTurn
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.intents import SalesIntent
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
    return SalesChatResponse(
        reply=reply, intent=state.intent.value, session_id=request.conversation_id,
        subject=SalesSubject(subject_id=state.subject_id, subject_name=state.subject_name) if state.subject_id else None,
        sub_subject=SalesSubject(sub_subject_id=state.sub_subject_id, sub_subject_name=state.sub_subject_name)
        if state.sub_subject_id else None,
        lead_captured=lead_id is not None, lead_id=lead_id,
    )
