"""在冻结的 HTTP 契约和营销用例之间转换，不生成会话 ID。"""

from api.contracts.sales import SalesChatRequest, SalesChatResponse, SalesSubject
from contexts.sales_assistant.application.chat import ChatReply, ChatTurn
from shared.infrastructure.web.response import ApiResponse


class SalesChatEnvelope(ApiResponse):
    data: SalesChatResponse


def to_turn(request: SalesChatRequest) -> ChatTurn:
    return ChatTurn(
        conversation_id=request.conversation_id, message=request.message, user_id=request.user_id,
        subject_id=request.context.subject_id, sub_subject_id=request.context.sub_subject_id,
    )


def to_response(result: ChatReply) -> SalesChatResponse:
    state = result.state
    return SalesChatResponse(
        reply=result.reply,
        intent=result.intent.value,
        session_id=result.session_id,
        courses=result.courses,
        subject=SalesSubject(subject_id=state.subject_id, subject_name=state.subject_name)
        if state.subject_id
        else None,
        sub_subject=SalesSubject(sub_subject_id=state.sub_subject_id, sub_subject_name=state.sub_subject_name)
        if state.sub_subject_id
        else None,
        lead_captured=result.lead_id is not None,
        lead_id=result.lead_id,
    )
