"""后台仓储实现（SQLAlchemy + MySQL 8）。

每个方法自己开一个短会话：后台线程与请求线程不共享 Session（SQLAlchemy Session 非线程安全）。
返回统一是 snake_case 字典，字段名与 DB 列一致，camelCase 转换只在接口层做。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import aliased

from contexts.admin_console.domain.constants import (
    ASSISTANT_TYPE_SALES,
    ASSISTANT_TYPE_TEACHING,
    CONVERSATION_ROLE_USER,
    STATUS_PUBLISHED,
)
from contexts.admin_console.domain.models import (
    ConversationMessage,
    ConversationSummary,
    LeadRecord,
)
from shared.common.exception.base import BusinessRuleViolationException
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import (
    new_admin_id,
    new_audit_id,
    new_kb_chunk_id,
    new_kb_index_version_id,
    new_kb_setting_id,
)
from shared.infrastructure.db.models.admin import AdminAuditLog, AdminUser
from shared.infrastructure.db.models.kb import (
    KbChunk,
    KbDocument,
    KbIndexVersion,
    KbRetrievalSetting,
)
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.db.models.sales_messages import SalesMessage
from shared.infrastructure.db.models.teaching_messages import TeachingMessage


def _row(model: Any, instance: Any) -> dict[str, Any]:
    """ORM 实例 -> 字典（只取列）。"""
    return {
        column.name: getattr(instance, column.name)
        for column in model.__table__.columns
    }


class SqlDocumentRepository:
    """kb_documents。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def add(self, document: dict[str, Any]) -> None:
        payload = dict(document)
        payload.setdefault("id", None)
        with self._factory() as session:
            session.add(KbDocument(**payload))
            session.commit()

    def get(self, document_id: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.get(KbDocument, document_id)
            return _row(KbDocument, instance) if instance is not None else None

    def list(
        self,
        *,
        kb_type: str,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._factory() as session:
            statement = select(KbDocument).where(KbDocument.kb_type == kb_type)
            if keyword:
                pattern = f"%{keyword}%"
                statement = statement.where(
                    KbDocument.title.like(pattern) | KbDocument.file_name.like(pattern)
                )
            if status:
                statement = statement.where(KbDocument.status == status)
            total = session.scalar(
                select(func.count()).select_from(statement.subquery())
            ) or 0
            statement = statement.order_by(KbDocument.created_at.desc(), KbDocument.id.desc())
            statement = statement.offset((page - 1) * page_size).limit(page_size)
            items = [_row(KbDocument, item) for item in session.scalars(statement)]
            return items, int(total)

    def update(self, document_id: str, **fields: Any) -> None:
        if not fields:
            return
        with self._factory() as session:
            instance = session.get(KbDocument, document_id)
            if instance is None:
                return
            for key, value in fields.items():
                setattr(instance, key, value)
            instance.updated_at = utcnow()
            session.commit()

    def delete(self, document_id: str) -> None:
        with self._factory() as session:
            instance = session.get(KbDocument, document_id)
            if instance is None:
                return
            session.delete(instance)
            session.commit()

    def list_by_statuses(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        """按状态取资料（重启自愈用：捞出卡在中间态的）。"""
        if not statuses:
            return []
        with self._factory() as session:
            statement = (
                select(KbDocument)
                .where(KbDocument.status.in_(statuses))
                .order_by(KbDocument.created_at, KbDocument.id)
            )
            return [_row(KbDocument, item) for item in session.scalars(statement)]

    def list_publishable(
        self, kb_type: str, extra_ids: tuple[str, ...] = ()
    ) -> list[dict[str, Any]]:
        """可进索引的资料：已发布 + 启用，外加本次正在发布的资料。"""
        with self._factory() as session:
            statement = select(KbDocument).where(
                KbDocument.kb_type == kb_type,
                KbDocument.is_enabled.is_(True),
            )
            if extra_ids:
                statement = statement.where(
                    (KbDocument.status == STATUS_PUBLISHED) | (KbDocument.id.in_(extra_ids))
                )
            else:
                statement = statement.where(KbDocument.status == STATUS_PUBLISHED)
            statement = statement.order_by(KbDocument.id)
            return [_row(KbDocument, item) for item in session.scalars(statement)]


class SqlChunkRepository:
    """kb_chunks。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def replace_for_document(
        self, document_id: str, kb_type: str, drafts: list[Any]
    ) -> list[dict[str, Any]]:
        with self._factory() as session:
            existing = session.scalars(
                select(KbChunk).where(KbChunk.document_id == document_id)
            ).all()
            for item in existing:
                session.delete(item)
            session.flush()
            created: list[dict[str, Any]] = []
            for draft in drafts:
                instance = KbChunk(
                    id=new_kb_chunk_id(),
                    document_id=document_id,
                    kb_type=kb_type,
                    seq=draft.seq,
                    text=draft.text,
                    heading_path=draft.heading_path or None,
                    page_no=draft.page_no,
                    char_count=len(draft.text),
                    is_enabled=True,
                )
                session.add(instance)
                created.append(_row(KbChunk, instance))
            session.commit()
            return created

    def list(
        self, document_id: str, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[dict[str, Any]], int]:
        with self._factory() as session:
            statement = select(KbChunk).where(KbChunk.document_id == document_id)
            total = session.scalar(
                select(func.count()).select_from(statement.subquery())
            ) or 0
            statement = statement.order_by(KbChunk.seq, KbChunk.id)
            statement = statement.offset((page - 1) * page_size).limit(page_size)
            items = [_row(KbChunk, item) for item in session.scalars(statement)]
            return items, int(total)

    def get(self, chunk_id: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.get(KbChunk, chunk_id)
            return _row(KbChunk, instance) if instance is not None else None

    def update(self, chunk_id: str, **fields: Any) -> None:
        if not fields:
            return
        with self._factory() as session:
            instance = session.get(KbChunk, chunk_id)
            if instance is None:
                return
            for key, value in fields.items():
                setattr(instance, key, value)
            instance.updated_at = utcnow()
            session.commit()

    def count_by_document(self, document_id: str) -> int:
        with self._factory() as session:
            count = session.scalar(
                select(func.count())
                .select_from(KbChunk)
                .where(KbChunk.document_id == document_id)
            )
            return int(count or 0)

    def list_for_documents(self, document_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        """取可进索引的切片（is_enabled=true）。"""
        if not document_ids:
            return []
        with self._factory() as session:
            statement = (
                select(KbChunk)
                .where(KbChunk.document_id.in_(document_ids), KbChunk.is_enabled.is_(True))
                .order_by(KbChunk.document_id, KbChunk.seq, KbChunk.id)
            )
            return [_row(KbChunk, item) for item in session.scalars(statement)]


class SqlIndexVersionRepository:
    """kb_index_versions。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def next_version_no(self, kb_type: str) -> int:
        with self._factory() as session:
            current = session.scalar(
                select(func.max(KbIndexVersion.version_no)).where(
                    KbIndexVersion.kb_type == kb_type
                )
            )
            return int(current or 0) + 1

    def add(self, version: dict[str, Any]) -> dict[str, Any]:
        payload = dict(version)
        payload["id"] = payload.get("id") or new_kb_index_version_id()
        with self._factory() as session:
            instance = KbIndexVersion(**payload)
            session.add(instance)
            session.commit()
            return _row(KbIndexVersion, instance)

    def list(self, kb_type: str) -> list[dict[str, Any]]:
        with self._factory() as session:
            statement = (
                select(KbIndexVersion)
                .where(KbIndexVersion.kb_type == kb_type)
                .order_by(KbIndexVersion.version_no.desc())
            )
            return [_row(KbIndexVersion, item) for item in session.scalars(statement)]

    def get(self, version_id: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.get(KbIndexVersion, version_id)
            return _row(KbIndexVersion, instance) if instance is not None else None

    def activate(self, kb_type: str, version_id: str) -> dict[str, Any]:
        """把该库其它版本置为非生效，再把目标版本置为生效（同一事务）。"""
        with self._factory() as session:
            for instance in session.scalars(
                select(KbIndexVersion).where(KbIndexVersion.kb_type == kb_type)
            ):
                instance.is_active = False
            target = session.get(KbIndexVersion, version_id)
            if target is None:
                session.rollback()
                raise KeyError(version_id)
            target.is_active = True
            session.commit()
            return _row(KbIndexVersion, target)


class SqlRetrievalSettingRepository:
    """kb_retrieval_settings。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def get(self, kb_type: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.scalar(
                select(KbRetrievalSetting).where(KbRetrievalSetting.kb_type == kb_type)
            )
            return _row(KbRetrievalSetting, instance) if instance is not None else None

    def upsert(
        self, kb_type: str, *, threshold: float, top_k: int, updated_by: str
    ) -> dict[str, Any]:
        with self._factory() as session:
            instance = session.scalar(
                select(KbRetrievalSetting).where(KbRetrievalSetting.kb_type == kb_type)
            )
            if instance is None:
                instance = KbRetrievalSetting(id=new_kb_setting_id(), kb_type=kb_type)
                session.add(instance)
            instance.threshold = threshold
            instance.top_k = top_k
            instance.updated_by = updated_by
            instance.updated_at = utcnow()
            session.commit()
            return _row(KbRetrievalSetting, instance)


class SqlAdminUserRepository:
    """admin_users。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def get_by_username(self, username: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.scalar(
                select(AdminUser).where(AdminUser.username == username)
            )
            return _row(AdminUser, instance) if instance is not None else None

    def get(self, admin_id: str) -> dict[str, Any] | None:
        with self._factory() as session:
            instance = session.get(AdminUser, admin_id)
            return _row(AdminUser, instance) if instance is not None else None

    def list(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        with self._factory() as session:
            statement = select(AdminUser)
            if keyword:
                pattern = f"%{keyword}%"
                statement = statement.where(
                    AdminUser.username.like(pattern)
                    | AdminUser.display_name.like(pattern)
                )
            total = session.scalar(
                select(func.count()).select_from(statement.subquery())
            ) or 0
            statement = statement.order_by(
                AdminUser.created_at.desc(), AdminUser.id.desc()
            )
            statement = statement.offset((page - 1) * page_size).limit(page_size)
            items = [_row(AdminUser, item) for item in session.scalars(statement)]
            return items, int(total)

    def add(self, user: dict[str, Any]) -> dict[str, Any]:
        payload = dict(user)
        payload["id"] = payload.get("id") or new_admin_id()
        with self._factory() as session:
            instance = AdminUser(**payload)
            session.add(instance)
            session.commit()
            return _row(AdminUser, instance)

    def update(self, admin_id: str, **fields: Any) -> dict[str, Any]:
        with self._factory() as session:
            instance = session.get(AdminUser, admin_id)
            if instance is None:
                raise KeyError(admin_id)
            for key, value in fields.items():
                setattr(instance, key, value)
            instance.updated_at = utcnow()
            session.commit()
            return _row(AdminUser, instance)

    def delete(self, admin_id: str) -> None:
        with self._factory() as session:
            instance = session.get(AdminUser, admin_id)
            if instance is None:
                return
            session.delete(instance)
            session.commit()

    def touch_login(self, admin_id: str, when: datetime) -> None:
        with self._factory() as session:
            instance = session.get(AdminUser, admin_id)
            if instance is None:
                return
            instance.last_login_at = when
            session.commit()


class SqlAuditRepository:
    """admin_audit_logs（只写不读；审计查询页属 M4 模块，待确认后实现）。"""

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    def write(
        self,
        *,
        admin_id: str,
        action: str,
        target_type: str,
        target_id: str | None,
        result: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self._factory() as session:
            session.add(
                AdminAuditLog(
                    id=new_audit_id(),
                    admin_id=admin_id,
                    action=action,
                    target_type=target_type,
                    target_id=target_id,
                    result=result,
                    detail=detail,
                )
            )
            session.commit()


class SqlConversationRepository:
    """sales_messages / teaching_messages 会话消息读写（D-17 按表名选表）。

    按 assistant_type 选物理表：sales -> SalesMessage，teaching -> TeachingMessage。
    会话列表按 conversation_id + user_id 分组；首问取该会话第一条 user 消息，
    关键字匹配走 EXISTS 子查询，保证 count/min/max 仍反映整个会话而非命中子集。
    """

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    @staticmethod
    def _model(assistant_type: str) -> Any:
        if assistant_type == ASSISTANT_TYPE_SALES:
            return SalesMessage
        if assistant_type == ASSISTANT_TYPE_TEACHING:
            return TeachingMessage
        raise BusinessRuleViolationException("助手类型只能是 sales 或 teaching")

    @staticmethod
    def _to_message(row: Any, assistant_type: str) -> ConversationMessage:
        sources = row.sources
        return ConversationMessage(
            message_id=str(row.id),
            conversation_id=str(row.conversation_id),
            assistant_type=assistant_type,
            user_id=row.user_id,
            role=str(row.role),
            message=str(row.message),
            sources=tuple(sources) if sources else None,
            created_at=row.created_at,
        )

    def list_conversations(
        self,
        *,
        assistant_type: str,
        user_id: str | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        model = self._model(assistant_type)
        alias = aliased(model)
        # 归组键是 (conversation_id, user_id)，相关子查询必须按同样的键关联，
        # 否则同一会话里不同 user_id 的行会互相串首问 / 关键字命中。
        first_user_msg = (
            select(alias.message)
            .where(
                alias.conversation_id == model.conversation_id,
                func.coalesce(alias.user_id, "") == func.coalesce(model.user_id, ""),
                alias.role == CONVERSATION_ROLE_USER,
            )
            .order_by(alias.created_at, alias.id)
            .limit(1)
            .correlate(model)
            .scalar_subquery()
        )
        with self._factory() as session:
            statement = select(
                model.conversation_id,
                model.user_id,
                func.count(model.id).label("message_count"),
                func.min(model.created_at).label("started_at"),
                func.max(model.created_at).label("last_active_at"),
                first_user_msg.label("first_question"),
            )
            filters: list[Any] = []
            if user_id:
                filters.append(model.user_id == user_id)
            if start_at is not None:
                filters.append(model.created_at >= start_at)
            if end_at is not None:
                filters.append(model.created_at <= end_at)
            if keyword:
                kw_alias = aliased(model)
                filters.append(
                    select(kw_alias.id)
                    .where(
                        kw_alias.conversation_id == model.conversation_id,
                        func.coalesce(kw_alias.user_id, "") == func.coalesce(model.user_id, ""),
                        kw_alias.message.like(f"%{keyword}%"),
                    )
                    .exists()
                )
            if filters:
                statement = statement.where(*filters)
            statement = statement.group_by(model.conversation_id, model.user_id)
            total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
            paged = (
                statement.order_by(func.max(model.created_at).desc(), model.conversation_id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            rows = session.execute(paged).all()
            items = [
                ConversationSummary(
                    conversation_id=str(row.conversation_id),
                    assistant_type=assistant_type,
                    user_id=row.user_id,
                    message_count=int(row.message_count),
                    first_question=str(row.first_question or ""),
                    started_at=row.started_at,
                    last_active_at=row.last_active_at,
                )
                for row in rows
            ]
            return items, int(total)

    def list_messages(
        self,
        *,
        assistant_type: str,
        conversation_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        model = self._model(assistant_type)
        with self._factory() as session:
            statement = select(model).where(model.conversation_id == conversation_id)
            total = session.scalar(
                select(func.count()).select_from(statement.subquery())
            ) or 0
            statement = (
                statement.order_by(model.created_at, model.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            rows = session.scalars(statement).all()
            return [self._to_message(row, assistant_type) for row in rows], int(total)

    def get_message(self, assistant_type: str, message_id: str) -> ConversationMessage | None:
        model = self._model(assistant_type)
        with self._factory() as session:
            instance = session.get(model, message_id)
            if instance is None:
                return None
            return self._to_message(instance, assistant_type)

    def add_message(self, message: ConversationMessage) -> ConversationMessage:
        model = self._model(message.assistant_type)
        with self._factory() as session:
            session.add(
                model(
                    id=message.message_id,
                    conversation_id=message.conversation_id,
                    user_id=message.user_id,
                    role=message.role,
                    message=message.message,
                    sources=list(message.sources) if message.sources else None,
                    created_at=message.created_at,
                )
            )
            session.commit()
        return message

    def delete_conversation(self, assistant_type: str, conversation_id: str) -> int:
        model = self._model(assistant_type)
        with self._factory() as session:
            result = session.execute(
                delete(model).where(model.conversation_id == conversation_id)
            )
            session.commit()
            return int(result.rowcount or 0)

    def delete_message(self, assistant_type: str, message_id: str) -> bool:
        model = self._model(assistant_type)
        with self._factory() as session:
            instance = session.get(model, message_id)
            if instance is None:
                return False
            session.delete(instance)
            session.commit()
            return True


class SqlLeadRepository:
    """leads 只读查询（D-18 M9）。

    只做 SELECT：按创建时间倒序分页，支持状态 / 渠道 / 时间范围筛选。
    返回原始联系方式，脱敏由接口层统一完成；完整联系方式不出后台。
    """

    def __init__(self, session_factory: Any) -> None:
        self._factory = session_factory

    @staticmethod
    def _to_record(row: Lead) -> LeadRecord:
        return LeadRecord(
            lead_id=str(row.id),
            phone=row.phone,
            wechat=row.wechat,
            intent_subject=row.intent_subject,
            intent_position=row.intent_position,
            channel=row.channel,
            status=str(row.status),
            vip_reported=bool(row.vip_reported),
            created_at=row.created_at,
        )

    def list_leads(
        self,
        *,
        status: str | None = None,
        channel: str | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LeadRecord], int]:
        with self._factory() as session:
            statement = select(Lead)
            filters: list[Any] = []
            if status:
                filters.append(Lead.status == status)
            if channel:
                filters.append(Lead.channel == channel)
            if start_at is not None:
                filters.append(Lead.created_at >= start_at)
            if end_at is not None:
                filters.append(Lead.created_at <= end_at)
            if filters:
                statement = statement.where(*filters)
            total = session.scalar(
                select(func.count()).select_from(statement.subquery())
            ) or 0
            paged = (
                statement.order_by(Lead.created_at.desc(), Lead.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            rows = session.scalars(paged).all()
            return [self._to_record(row) for row in rows], int(total)
