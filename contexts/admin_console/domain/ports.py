"""后台管理的端口定义（领域层只认协议，不认实现）。

实现放在 infrastructure；application 只依赖这里的协议，方便注入假实现做单测。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from contexts.admin_console.domain.chunking import ChunkDraft
from contexts.admin_console.domain.models import (
    ConversationMessage,
    ConversationSummary,
    LeadRecord,
    TaskState,
)


@runtime_checkable
class DocumentRepositoryPort(Protocol):
    """kb_documents 读写。"""

    def add(self, document: dict[str, Any]) -> None: ...

    def get(self, document_id: str) -> dict[str, Any] | None: ...

    def list(
        self,
        *,
        kb_type: str,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]: ...

    def update(self, document_id: str, **fields: Any) -> None: ...

    def delete(self, document_id: str) -> None: ...

    def list_publishable(self, kb_type: str, extra_ids: tuple[str, ...] = ()) -> list[dict[str, Any]]: ...

    def list_by_statuses(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]: ...


@runtime_checkable
class ChunkRepositoryPort(Protocol):
    """kb_chunks 读写。"""

    def replace_for_document(
        self, document_id: str, kb_type: str, drafts: list[ChunkDraft]
    ) -> list[dict[str, Any]]: ...

    def list(
        self, document_id: str, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[dict[str, Any]], int]: ...

    def get(self, chunk_id: str) -> dict[str, Any] | None: ...

    def update(self, chunk_id: str, **fields: Any) -> None: ...

    def count_by_document(self, document_id: str) -> int: ...

    def list_for_documents(self, document_ids: tuple[str, ...]) -> list[dict[str, Any]]: ...


@runtime_checkable
class IndexVersionRepositoryPort(Protocol):
    """kb_index_versions 读写。"""

    def next_version_no(self, kb_type: str) -> int: ...

    def add(self, version: dict[str, Any]) -> dict[str, Any]: ...

    def list(self, kb_type: str) -> list[dict[str, Any]]: ...

    def get(self, version_id: str) -> dict[str, Any] | None: ...

    def activate(self, kb_type: str, version_id: str) -> dict[str, Any]: ...


@runtime_checkable
class RetrievalSettingRepositoryPort(Protocol):
    """kb_retrieval_settings 读写。"""

    def get(self, kb_type: str) -> dict[str, Any] | None: ...

    def upsert(
        self, kb_type: str, *, threshold: float, top_k: int, updated_by: str
    ) -> dict[str, Any]: ...


@runtime_checkable
class AdminUserRepositoryPort(Protocol):
    """admin_users 读写。"""

    def get_by_username(self, username: str) -> dict[str, Any] | None: ...

    def get(self, admin_id: str) -> dict[str, Any] | None: ...

    def list(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]: ...

    def add(self, user: dict[str, Any]) -> dict[str, Any]: ...

    def update(self, admin_id: str, **fields: Any) -> dict[str, Any]: ...

    def delete(self, admin_id: str) -> None: ...

    def touch_login(self, admin_id: str, when: datetime) -> None: ...


@runtime_checkable
class AuditRepositoryPort(Protocol):
    """admin_audit_logs 写入（只记元信息，不记正文）。"""

    def write(
        self,
        *,
        admin_id: str,
        action: str,
        target_type: str,
        target_id: str | None,
        result: str,
        detail: dict[str, Any] | None = None,
    ) -> None: ...


@runtime_checkable
class FileStoragePort(Protocol):
    """上传文件落盘。"""

    def save(self, *, kb_type: str, document_id: str, file_name: str, content: bytes) -> str: ...

    def read(self, storage_path: str) -> bytes: ...

    def remove(self, storage_path: str) -> None: ...


@runtime_checkable
class DocumentParserPort(Protocol):
    """把上传文件解析成带页码的纯文本。"""

    def parse(self, *, storage_path: str, file_ext: str) -> list[tuple[int, str]]: ...


@runtime_checkable
class EmbedderPort(Protocol):
    """文本向量化。"""

    @property
    def model_name(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def encode(self, texts: list[str]) -> list[list[float]]: ...


@runtime_checkable
class IndexBuilderPort(Protocol):
    """写索引目录 + 建版本。"""

    def build(
        self,
        *,
        kb_type: str,
        version_no: int,
        chunks: list[dict[str, Any]],
        embedder: EmbedderPort,
    ) -> dict[str, Any]: ...


@runtime_checkable
class TaskRegistryPort(Protocol):
    """异步任务注册表（进程内；契约里没有 kbt_ 任务表）。"""

    def create(self, *, kb_type: str, document_id: str | None) -> TaskState: ...

    def get(self, task_id: str) -> TaskState | None: ...

    def update(self, task_id: str, **fields: Any) -> TaskState | None: ...


@runtime_checkable
class TokenStorePort(Protocol):
    """登录令牌（进程内，登录态随进程重启失效）。"""

    def issue(self, admin_id: str, *, ttl_seconds: int) -> tuple[str, datetime]: ...

    def resolve(self, token: str) -> str | None: ...

    def revoke(self, token: str) -> None: ...


@runtime_checkable
class PasswordHasherPort(Protocol):
    """口令哈希（只存哈希，永不回显）。"""

    def hash(self, password: str) -> str: ...

    def verify(self, password: str, password_hash: str) -> bool: ...


@runtime_checkable
class KnowledgeSearchPort(Protocol):
    """按集合 + active 版本检索（D-19）。"""

    def search_raw(self, query: str, top_k: int, collection: str) -> list[dict[str, Any]]: ...

    def active_index_status(self, kb_type: str) -> dict[str, Any]: ...

    def version_index_status(self, kb_type: str, version_no: int) -> dict[str, Any]: ...


@runtime_checkable
class ConversationRepositoryPort(Protocol):
    """sales_messages / teaching_messages 会话消息读写（D-17 按表名选表）。

    会话 = 同一 conversation_id 下的一组消息；列表按会话分组，
    详情按 conversation_id 拉消息。所有查询都是确定性的，不走 LLM。
    """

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
    ) -> tuple[list[ConversationSummary], int]: ...

    def list_messages(
        self,
        *,
        assistant_type: str,
        conversation_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]: ...

    def get_message(self, assistant_type: str, message_id: str) -> ConversationMessage | None: ...

    def add_message(self, message: ConversationMessage) -> ConversationMessage: ...

    def delete_conversation(self, assistant_type: str, conversation_id: str) -> int: ...

    def delete_message(self, assistant_type: str, message_id: str) -> bool: ...


@runtime_checkable
class LeadRepositoryPort(Protocol):
    """leads 只读查询（D-18 M9：后台只读，写入归 sales_assistant）。"""

    def list_leads(
        self,
        *,
        status: str | None = None,
        channel: str | None = None,
        start_at: datetime | None = None,
        end_at: datetime | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LeadRecord], int]: ...


@runtime_checkable
class BackgroundRunnerPort(Protocol):
    """后台线程执行器（向量化是慢操作，不能阻塞请求）。"""

    def submit(self, func: Any, *args: Any, **kwargs: Any) -> None: ...
