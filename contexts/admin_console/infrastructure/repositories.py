"""后台仓储实现（SQLAlchemy + MySQL 8）。

每个方法自己开一个短会话：后台线程与请求线程不共享 Session（SQLAlchemy Session 非线程安全）。
返回统一是 snake_case 字典，字段名与 DB 列一致，camelCase 转换只在接口层做。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select

from contexts.admin_console.domain.constants import STATUS_PUBLISHED
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import (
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
