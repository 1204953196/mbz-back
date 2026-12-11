"""读写 FR-006 营销消息，共用请求的 SQLAlchemy Session。"""

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.sales_assistant.application.support_turn import SupportTurn
from contexts.sales_assistant.domain.contacts import redact_contacts
from shared.common.exception.base import InternalErrorException
from shared.common.util.id_util import new_message_id
from shared.infrastructure.db.models.sales_messages import SalesMessage


class ConversationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def save_turn(self, turn: SupportTurn, reply: str, faq_title: str | None = None) -> None:
        """仅在两条 INSERT 均成功后提交本轮问答。"""
        try:
            for role, message in (("user", turn.message), ("assistant", reply)):
                self.session.add(SalesMessage(
                    id=new_message_id(), conversation_id=turn.conversation_id, user_id=turn.user_id,
                    role=role, message=redact_contacts(message),
                    sources=[{"title": faq_title}] if role == "assistant" and faq_title else None,
                ))
                self.session.flush()
            self.session.commit()
        except SQLAlchemyError:
            self.session.rollback()
            raise InternalErrorException("本轮咨询记录保存失败，请稍后重试") from None

    def history(self, conversation_id: str) -> list[SalesMessage]:
        query = (
            select(SalesMessage)
            .where(SalesMessage.conversation_id == conversation_id)
            .order_by(SalesMessage.created_at, SalesMessage.id)
        )
        try:
            return list(self.session.scalars(query))
        except SQLAlchemyError:
            raise InternalErrorException("咨询记录查询失败，请稍后重试") from None
