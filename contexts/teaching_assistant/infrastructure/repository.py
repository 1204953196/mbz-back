"""teaching_messages 仓库：组员3 独占写入（D-17）。"""

from __future__ import annotations

from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.teaching_assistant.domain.constants import HISTORY_LIMIT
from contexts.teaching_assistant.domain.errors import ConversationStoreException
from contexts.teaching_assistant.domain.models import ConversationMessage, ConversationSummary
from shared.infrastructure.db.models.teaching_messages import TeachingMessage


class SqlAlchemyConversationRepository:
    """基于 SQLAlchemy Session 的助教会话仓库。"""

    def __init__(self, session: Session) -> None:
        self._session = session

    def save_messages(self, messages: list[ConversationMessage]) -> None:
        """保存一轮消息；一个事务内写入 user + assistant。"""
        rows = [self._to_row(message) for message in messages]
        try:
            self._session.add_all(rows)
            self._session.commit()
        except SQLAlchemyError as exc:
            self._session.rollback()
            raise ConversationStoreException("助教会话记录写入失败") from exc

    def list_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        """按会话 ID + 学员 ID 分页拉取消息。"""
        page, page_size = _normalize_page(page, page_size)
        conditions = self._conversation_conditions(conversation_id, student_id)
        statement = (
            select(TeachingMessage)
            .where(*conditions)
            .order_by(
                TeachingMessage.created_at.asc(),
                case((TeachingMessage.role == "user", 0), else_=1),
                TeachingMessage.id.asc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        try:
            total = self._session.scalar(
                select(func.count()).select_from(TeachingMessage).where(*conditions)
            ) or 0
            rows = list(self._session.scalars(statement))
        except SQLAlchemyError as exc:
            raise ConversationStoreException("助教会话记录读取失败") from exc
        return [self._to_domain(row) for row in rows], int(total)

    def list_recent_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        limit: int = HISTORY_LIMIT,
    ) -> list[ConversationMessage]:
        """拉取最近 N 条消息，按时间正序返回（供多轮上下文注入）。"""
        limit = min(100, max(1, int(limit)))
        statement = (
            select(TeachingMessage)
            .where(*self._conversation_conditions(conversation_id, student_id))
            .order_by(TeachingMessage.created_at.desc(), TeachingMessage.id.desc())
            .limit(limit)
        )
        try:
            rows = list(self._session.scalars(statement))
        except SQLAlchemyError as exc:
            raise ConversationStoreException("助教会话记录读取失败") from exc
        return [self._to_domain(row) for row in reversed(rows)]

    @staticmethod
    def _conversation_conditions(conversation_id: str, student_id: str) -> list:
        """会话 + 学员过滤条件（列表查询与最近消息共用）。"""
        return [
            TeachingMessage.conversation_id == conversation_id,
            TeachingMessage.user_id == student_id,
        ]

    def list_conversations(
        self,
        *,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        """按学员 ID 分页拉取会话摘要。"""
        page, page_size = _normalize_page(page, page_size)
        statement = (
            select(
                TeachingMessage.conversation_id,
                TeachingMessage.user_id,
                func.count(TeachingMessage.id).label("message_count"),
                func.min(TeachingMessage.created_at).label("started_at"),
                func.max(TeachingMessage.created_at).label("last_message_at"),
            )
            .where(TeachingMessage.user_id == student_id)
            .group_by(TeachingMessage.conversation_id, TeachingMessage.user_id)
            .order_by(func.max(TeachingMessage.created_at).desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        try:
            total = self._session.scalar(
                select(func.count(func.distinct(TeachingMessage.conversation_id))).where(
                    TeachingMessage.user_id == student_id
                )
            ) or 0
            rows = self._session.execute(statement).all()
        except SQLAlchemyError as exc:
            raise ConversationStoreException("助教会话记录读取失败") from exc
        first_questions = self._first_questions(
            student_id, [row.conversation_id for row in rows]
        )
        summaries = [
            ConversationSummary(
                conversation_id=row.conversation_id,
                student_id=row.user_id,
                message_count=int(row.message_count),
                first_question=first_questions.get(row.conversation_id),
                started_at=row.started_at,
                last_message_at=row.last_message_at,
            )
            for row in rows
        ]
        return summaries, int(total)

    def _first_questions(
        self, student_id: str, conversation_ids: list[str]
    ) -> dict[str, str]:
        """批量取每个会话的第一条用户提问，作为历史列表标题。

        用一次 IN 查询聚合，避免列表接口对每条会话各查一次（N+1）。
        """
        if not conversation_ids:
            return {}
        statement = (
            select(TeachingMessage.conversation_id, TeachingMessage.message)
            .where(
                TeachingMessage.user_id == student_id,
                TeachingMessage.role == "user",
                TeachingMessage.conversation_id.in_(conversation_ids),
            )
            .order_by(
                TeachingMessage.conversation_id.asc(),
                TeachingMessage.created_at.asc(),
                TeachingMessage.id.asc(),
            )
        )
        try:
            rows = self._session.execute(statement).all()
        except SQLAlchemyError as exc:
            raise ConversationStoreException("助教会话记录读取失败") from exc
        questions: dict[str, str] = {}
        for conversation_id, message in rows:
            questions.setdefault(str(conversation_id), str(message))
        return questions

    @staticmethod
    def _to_row(message: ConversationMessage) -> TeachingMessage:
        row = TeachingMessage(
            id=message.message_id,
            conversation_id=message.conversation_id,
            user_id=message.user_id,
            role=message.role,
            message=message.message,
            sources=message.sources,
        )
        if message.created_at is not None:
            row.created_at = message.created_at
        return row

    @staticmethod
    def _to_domain(row: TeachingMessage) -> ConversationMessage:
        return ConversationMessage(
            message_id=row.id,
            conversation_id=row.conversation_id,
            user_id=row.user_id,
            role=row.role,
            message=row.message,
            sources=row.sources,
            created_at=row.created_at,
        )


def _normalize_page(page: int, page_size: int) -> tuple[int, int]:
    """页码至少为 1，每页条数限制在 1~100。"""
    page = max(1, int(page))
    page_size = min(100, max(1, int(page_size)))
    return page, page_size
