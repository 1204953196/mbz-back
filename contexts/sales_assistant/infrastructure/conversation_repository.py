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

    def save_turn(
        self,
        turn: SupportTurn,
        reply: str,
        faq_title: str | tuple[str, ...] | list[dict] | None = None,
    ) -> None:
        """仅在两条 INSERT 均成功后提交本轮问答。

        来源结构（D-20）：FAQ 直答写 {"sourceType": "faq", "title": ...}；
        kb 向量通道写 {"sourceType": "kb", "documentId": ..., "title": ..., "score": ...}。
        不改表结构，只是 sources JSON 数组内的元素多一个 sourceType。
        """
        if isinstance(faq_title, str):
            titles = (faq_title,)
        elif isinstance(faq_title, list):
            titles = None
        else:
            titles = faq_title
        if isinstance(faq_title, list):
            sources = list(faq_title)
        else:
            sources = [{"sourceType": "faq", "title": title} for title in titles] if titles else None
        try:
            for role, message in (("user", turn.message), ("assistant", reply)):
                self.session.add(SalesMessage(
                    id=new_message_id(), conversation_id=turn.conversation_id, user_id=turn.user_id,
                    role=role, message=redact_contacts(message),
                    sources=sources if role == "assistant" else None,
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
