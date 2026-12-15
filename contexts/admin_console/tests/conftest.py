"""后台管理用例测试用的假端口。

不碰 DB、不碰网络、不依赖真实模型（假 embedder），测试可离线跑。
"""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from contexts.admin_console.domain.models import (
    ConversationMessage,
    ConversationSummary,
    LeadRecord,
    TaskState,
)
from shared.common.util.date_util import utcnow

# pytest 只从测试文件祖先链加载 conftest；根 tests/conftest.py 不在
# contexts/admin_console/tests 的祖先链上，显式导入其 MySQL 夹具。
from tests.conftest import db_session, engine, test_database_url  # noqa: F401


class FakeDocumentRepository:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def add(self, document: dict[str, Any]) -> None:
        payload = dict(document)
        payload.setdefault("created_at", utcnow())
        payload.setdefault("updated_at", utcnow())
        self.rows[payload["id"]] = payload

    def get(self, document_id: str) -> dict[str, Any] | None:
        row = self.rows.get(document_id)
        return dict(row) if row else None

    def list(
        self,
        *,
        kb_type: str,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        items = [row for row in self.rows.values() if row["kb_type"] == kb_type]
        if keyword:
            items = [
                row
                for row in items
                if keyword in row["title"] or keyword in row["file_name"]
            ]
        if status:
            items = [row for row in items if row["status"] == status]
        total = len(items)
        start = (page - 1) * page_size
        return [dict(row) for row in items[start : start + page_size]], total

    def update(self, document_id: str, **fields: Any) -> None:
        row = self.rows.get(document_id)
        if row is not None:
            row.update(fields)

    def delete(self, document_id: str) -> None:
        self.rows.pop(document_id, None)

    def list_by_statuses(self, statuses: tuple[str, ...]) -> list[dict[str, Any]]:
        if not statuses:
            return []
        return [
            dict(row) for row in self.rows.values() if row.get("status") in statuses
        ]

    def list_publishable(
        self, kb_type: str, extra_ids: tuple[str, ...] = ()
    ) -> list[dict[str, Any]]:
        result = []
        for row in self.rows.values():
            if row["kb_type"] != kb_type or not row.get("is_enabled", True):
                continue
            if row["status"] == "published" or row["id"] in extra_ids:
                result.append(dict(row))
        return result


class FakeChunkRepository:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self._seq = 0

    def replace_for_document(
        self, document_id: str, kb_type: str, drafts: list[Any]
    ) -> list[dict[str, Any]]:
        for key in [k for k, v in self.rows.items() if v["document_id"] == document_id]:
            del self.rows[key]
        created = []
        for draft in drafts:
            self._seq += 1
            chunk_id = f"kbc_{self._seq:012d}"
            row = {
                "id": chunk_id,
                "document_id": document_id,
                "kb_type": kb_type,
                "seq": draft.seq,
                "text": draft.text,
                "heading_path": draft.heading_path or None,
                "page_no": draft.page_no,
                "char_count": len(draft.text),
                "is_enabled": True,
                "created_at": utcnow(),
                "updated_at": utcnow(),
            }
            self.rows[chunk_id] = row
            created.append(dict(row))
        return created

    def list(
        self, document_id: str, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[dict[str, Any]], int]:
        items = [row for row in self.rows.values() if row["document_id"] == document_id]
        items.sort(key=lambda row: row["seq"])
        total = len(items)
        start = (page - 1) * page_size
        return [dict(row) for row in items[start : start + page_size]], total

    def get(self, chunk_id: str) -> dict[str, Any] | None:
        row = self.rows.get(chunk_id)
        return dict(row) if row else None

    def update(self, chunk_id: str, **fields: Any) -> None:
        row = self.rows.get(chunk_id)
        if row is not None:
            row.update(fields)

    def count_by_document(self, document_id: str) -> int:
        return len([r for r in self.rows.values() if r["document_id"] == document_id])

    def list_for_documents(self, document_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        return [
            dict(row)
            for row in self.rows.values()
            if row["document_id"] in document_ids and row["is_enabled"]
        ]


class FakeVersionRepository:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def next_version_no(self, kb_type: str) -> int:
        numbers = [r["version_no"] for r in self.rows.values() if r["kb_type"] == kb_type]
        return max(numbers, default=0) + 1

    def add(self, version: dict[str, Any]) -> dict[str, Any]:
        payload = dict(version)
        payload["id"] = payload.get("id") or f"kbi_{len(self.rows) + 1:012d}"
        payload.setdefault("created_at", utcnow())
        self.rows[payload["id"]] = payload
        return dict(payload)

    def list(self, kb_type: str) -> list[dict[str, Any]]:
        items = [dict(r) for r in self.rows.values() if r["kb_type"] == kb_type]
        items.sort(key=lambda row: row["version_no"], reverse=True)
        return items

    def get(self, version_id: str) -> dict[str, Any] | None:
        row = self.rows.get(version_id)
        return dict(row) if row else None

    def activate(self, kb_type: str, version_id: str) -> dict[str, Any]:
        for row in self.rows.values():
            if row["kb_type"] == kb_type:
                row["is_active"] = False
        target = self.rows[version_id]
        target["is_active"] = True
        return dict(target)


class FakeSettingRepository:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    def get(self, kb_type: str) -> dict[str, Any] | None:
        row = self.rows.get(kb_type)
        return dict(row) if row else None

    def upsert(
        self, kb_type: str, *, threshold: float, top_k: int, updated_by: str
    ) -> dict[str, Any]:
        row = self.rows.setdefault(kb_type, {"kb_type": kb_type, "id": f"kbs_{kb_type}"})
        row.update(
            {
                "threshold": threshold,
                "top_k": top_k,
                "updated_by": updated_by,
                "updated_at": utcnow(),
            }
        )
        return dict(row)


class FakeUserRepository:
    def __init__(self, users: list[dict[str, Any]] | None = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        for user in users or []:
            self.rows[user["id"]] = dict(user)

    def get_by_username(self, username: str) -> dict[str, Any] | None:
        for row in self.rows.values():
            if row["username"] == username:
                return dict(row)
        return None

    def get(self, admin_id: str) -> dict[str, Any] | None:
        row = self.rows.get(admin_id)
        return dict(row) if row else None

    def list(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        items = list(self.rows.values())
        if keyword:
            items = [
                row
                for row in items
                if keyword in row["username"] or keyword in row["display_name"]
            ]
        total = len(items)
        start = (page - 1) * page_size
        return [dict(row) for row in items[start : start + page_size]], total

    def add(self, user: dict[str, Any]) -> dict[str, Any]:
        payload = dict(user)
        payload.setdefault("id", f"adm_{len(self.rows) + 1:012d}")
        self.rows[payload["id"]] = payload
        return dict(payload)

    def update(self, admin_id: str, **fields: Any) -> dict[str, Any]:
        row = self.rows.get(admin_id)
        if row is None:
            raise KeyError(admin_id)
        row.update(fields)
        return dict(row)

    def delete(self, admin_id: str) -> None:
        self.rows.pop(admin_id, None)

    def touch_login(self, admin_id: str, when: Any) -> None:
        if admin_id in self.rows:
            self.rows[admin_id]["last_login_at"] = when


class FakeAuditRepository:
    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []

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
        self.entries.append(
            {
                "admin_id": admin_id,
                "action": action,
                "target_type": target_type,
                "target_id": target_id,
                "result": result,
                "detail": detail,
            }
        )


class FakeStorage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def save(
        self, *, kb_type: str, document_id: str, file_name: str, content: bytes
    ) -> str:
        path = f"data/kb/uploads/{kb_type}/{document_id}.txt"
        self.files[path] = content
        return path

    def read(self, storage_path: str) -> bytes:
        return self.files[storage_path]

    def remove(self, storage_path: str) -> None:
        self.files.pop(storage_path, None)


class FakeParser:
    def parse(self, *, storage_path: str, file_ext: str) -> list[tuple[int, str]]:
        return [(1, "# 标题\n\n正文内容第一段。\n\n## 二级标题\n\n正文内容第二段。")]


class FakeEmbedder:
    """确定性假 embedder（不依赖模型权重）。"""

    model_name = "fake-embedder"
    dim = 8

    def encode(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vectors.append([digest[index] / 255.0 for index in range(self.dim)])
        return vectors


class FakeIndexBuilder:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def build(
        self,
        *,
        kb_type: str,
        version_no: int,
        chunks: list[dict[str, Any]],
        embedder: Any,
    ) -> dict[str, Any]:
        self.calls.append(
            {"kb_type": kb_type, "version_no": version_no, "count": len(chunks)}
        )
        return {
            "versionNo": version_no,
            "indexDir": f"data/kb/{kb_type}/index/{version_no}",
            "modelName": embedder.model_name,
            "dim": embedder.dim,
            "chunkCount": len(chunks),
            "docCount": len({c["documentId"] for c in chunks}),
            "buildSeconds": 0.01,
        }


class FakeTaskRegistry:
    def __init__(self) -> None:
        self.rows: dict[str, TaskState] = {}

    def create(self, *, kb_type: str, document_id: str | None) -> TaskState:
        now = utcnow()
        state = TaskState(
            task_id=f"kbt_{len(self.rows) + 1:012d}",
            kb_type=kb_type,
            document_id=document_id,
            status="pending",
            stage="uploaded",
            percent=0,
            error_message=None,
            created_at=now,
            updated_at=now,
        )
        self.rows[state.task_id] = state
        return state

    def get(self, task_id: str) -> TaskState | None:
        return self.rows.get(task_id)

    def update(self, task_id: str, **fields: Any) -> TaskState | None:
        state = self.rows.get(task_id)
        if state is None:
            return None
        current = {
            "task_id": state.task_id,
            "kb_type": state.kb_type,
            "document_id": state.document_id,
            "status": state.status,
            "stage": state.stage,
            "percent": state.percent,
            "error_message": state.error_message,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
        }
        current.update({k: v for k, v in fields.items() if v is not None})
        current["updated_at"] = utcnow()
        updated = TaskState(**current)
        self.rows[task_id] = updated
        return updated


class FakeTokenStore:
    def __init__(self) -> None:
        self.tokens: dict[str, str] = {}

    def issue(self, admin_id: str, *, ttl_seconds: int) -> tuple[str, Any]:
        token = f"tok_{len(self.tokens) + 1}"
        self.tokens[token] = admin_id
        return token, utcnow()

    def resolve(self, token: str) -> str | None:
        return self.tokens.get(token)

    def revoke(self, token: str) -> None:
        self.tokens.pop(token, None)


class FakePasswordHasher:
    def hash(self, password: str) -> str:
        return f"fake$${hashlib.sha256(password.encode('utf-8')).hexdigest()}"

    def verify(self, password: str, password_hash: str) -> bool:
        return self.hash(password) == password_hash


class FakeSearch:
    def __init__(self, hits: list[dict[str, Any]] | None = None) -> None:
        self.hits = hits or []
        self.calls: list[tuple[str, int, str]] = []
        # 标记哪些版本的索引数据「不在」（模拟集合缺失 / 索引目录丢失）
        self.unavailable_versions: set[tuple[str, int]] = set()

    def search_raw(self, query: str, top_k: int, collection: str) -> list[dict[str, Any]]:
        self.calls.append((query, top_k, collection))
        return list(self.hits)

    def active_index_status(self, kb_type: str) -> dict[str, Any]:
        return {"available": True, "reason": None, "versionNo": 1, "chunkCount": 0}

    def version_index_status(self, kb_type: str, version_no: int) -> dict[str, Any]:
        if (kb_type, int(version_no)) in self.unavailable_versions:
            return {
                "available": False,
                "reason": "index_missing",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        return {
            "available": True,
            "reason": None,
            "versionNo": int(version_no),
            "chunkCount": 1,
        }


class FakeConversationRepository:
    """内存版会话仓储（D-17 按 assistant_type 分成两个逻辑表）。"""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        for row in rows or []:
            self.rows[row["id"]] = dict(row)

    def _by_type(self, assistant_type: str) -> list[dict[str, Any]]:
        return [row for row in self.rows.values() if row["assistant_type"] == assistant_type]

    def list_conversations(
        self,
        *,
        assistant_type: str,
        user_id: str | None = None,
        start_at: Any = None,
        end_at: Any = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        rows = self._by_type(assistant_type)
        if user_id:
            rows = [row for row in rows if row.get("user_id") == user_id]
        if start_at is not None:
            rows = [row for row in rows if row["created_at"] >= start_at]
        if end_at is not None:
            rows = [row for row in rows if row["created_at"] <= end_at]
        if keyword:
            rows = [row for row in rows if keyword in row["message"]]
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault(row["conversation_id"], []).append(row)
        summaries: list[ConversationSummary] = []
        for conv_id, items in groups.items():
            items.sort(key=lambda r: r["created_at"])
            first_question = next(
                (i["message"] for i in items if i["role"] == "user"), ""
            )
            summaries.append(
                ConversationSummary(
                    conversation_id=conv_id,
                    assistant_type=assistant_type,
                    user_id=items[0].get("user_id"),
                    message_count=len(items),
                    first_question=first_question,
                    started_at=items[0]["created_at"],
                    last_active_at=max(i["created_at"] for i in items),
                )
            )
        summaries.sort(key=lambda s: (s.last_active_at, s.conversation_id), reverse=True)
        total = len(summaries)
        start = (page - 1) * page_size
        return summaries[start : start + page_size], total

    def list_messages(
        self,
        *,
        assistant_type: str,
        conversation_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        rows = [
            row
            for row in self._by_type(assistant_type)
            if row["conversation_id"] == conversation_id
        ]
        rows.sort(key=lambda row: (row["created_at"], row["id"]))
        total = len(rows)
        start = (page - 1) * page_size
        return [self._to_message(row) for row in rows[start : start + page_size]], total

    def get_message(self, assistant_type: str, message_id: str) -> ConversationMessage | None:
        row = self.rows.get(message_id)
        if row is None or row["assistant_type"] != assistant_type:
            return None
        return self._to_message(row)

    def add_message(self, message: ConversationMessage) -> ConversationMessage:
        self.rows[message.message_id] = {
            "id": message.message_id,
            "assistant_type": message.assistant_type,
            "conversation_id": message.conversation_id,
            "user_id": message.user_id,
            "role": message.role,
            "message": message.message,
            "sources": list(message.sources) if message.sources else None,
            "created_at": message.created_at,
        }
        return message

    def delete_conversation(self, assistant_type: str, conversation_id: str) -> int:
        keys = [
            key
            for key, row in self.rows.items()
            if row["assistant_type"] == assistant_type
            and row["conversation_id"] == conversation_id
        ]
        for key in keys:
            self.rows.pop(key, None)
        return len(keys)

    def delete_message(self, assistant_type: str, message_id: str) -> bool:
        row = self.rows.get(message_id)
        if row is None or row["assistant_type"] != assistant_type:
            return False
        self.rows.pop(message_id, None)
        return True

    @staticmethod
    def _to_row(message: ConversationMessage) -> dict[str, Any]:
        return {
            "id": message.message_id,
            "assistant_type": message.assistant_type,
            "conversation_id": message.conversation_id,
            "user_id": message.user_id,
            "role": message.role,
            "message": message.message,
            "sources": list(message.sources) if message.sources else None,
            "created_at": message.created_at,
        }

    @staticmethod
    def _to_message(row: dict[str, Any]) -> ConversationMessage:
        sources = row.get("sources")
        return ConversationMessage(
            message_id=row["id"],
            conversation_id=row["conversation_id"],
            assistant_type=row["assistant_type"],
            user_id=row.get("user_id"),
            role=row["role"],
            message=row["message"],
            sources=tuple(sources) if sources else None,
            created_at=row["created_at"],
        )


class FakeLeadRepository:
    """内存版线索仓储（只读，按创建时间倒序分页）。"""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows: list[dict[str, Any]] = [dict(row) for row in rows or []]

    def list_leads(
        self,
        *,
        status: str | None = None,
        channel: str | None = None,
        start_at: Any = None,
        end_at: Any = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LeadRecord], int]:
        rows = list(self.rows)
        if status:
            rows = [row for row in rows if row["status"] == status]
        if channel:
            rows = [row for row in rows if row["channel"] == channel]
        if start_at is not None:
            rows = [row for row in rows if row["created_at"] >= start_at]
        if end_at is not None:
            rows = [row for row in rows if row["created_at"] <= end_at]
        rows.sort(key=lambda row: (row["created_at"], row["lead_id"]), reverse=True)
        total = len(rows)
        start = (page - 1) * page_size
        return [
            LeadRecord(**row) for row in rows[start : start + page_size]
        ], total


class SyncRunner:
    """同步执行后台任务（测试里不用真线程池）。"""

    def __init__(self) -> None:
        self.calls = 0

    def submit(self, func: Any, *args: Any, **kwargs: Any) -> None:
        self.calls += 1
        func(*args, **kwargs)


@pytest.fixture
def fakes() -> dict[str, Any]:
    """一套假端口。"""
    return {
        "documents": FakeDocumentRepository(),
        "chunks": FakeChunkRepository(),
        "versions": FakeVersionRepository(),
        "settings": FakeSettingRepository(),
        "audits": FakeAuditRepository(),
        "users": FakeUserRepository(),
        "storage": FakeStorage(),
        "parser": FakeParser(),
        "embedder": FakeEmbedder(),
        "index_builder": FakeIndexBuilder(),
        "tasks": FakeTaskRegistry(),
        "runner": SyncRunner(),
        "search": FakeSearch(),
        "tokens": FakeTokenStore(),
        "hasher": FakePasswordHasher(),
        "conversations": FakeConversationRepository(),
        "leads": FakeLeadRepository(),
    }
