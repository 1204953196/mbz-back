"""销售专用 Milvus REST v2 适配器。只缓存已核对的版本号，不缓存向量或访客问句。"""

import hashlib
import json
import math
import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

import httpx
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from contexts.sales_assistant.domain.contacts import redact_contacts
from contexts.sales_assistant.domain.recommendation import has_safe_course_name, sanitize_course_intro
from contexts.sales_assistant.infrastructure.faq_corpus import canonical_topics
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.embedder import EmbedderPort, get_embedder
from shared.infrastructure.retrieval.kb_index import KbIndexStore

_LOG = get_logger(__name__)
_BATCH = 64
COLLECTIONS = ("sales_faq", "sales_courses", "sales_kb")


@dataclass(frozen=True)
class Snapshot:
    collection: str
    revision: str
    count: int
    encoder: EmbedderPort
    read: Callable


def _revision(model: str, content: object) -> str:
    payload = json.dumps([model, content], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


def _course_records(sessions) -> list[dict]:
    records = []
    with sessions() as session:
        for course in session.scalars(select(Course).order_by(Course.id)):
            intro = sanitize_course_intro(course.intro)
            if not intro or not has_safe_course_name(course.name):
                continue
            for offset in range(0, len(intro), 96):
                records.append({
                    "text": course.name + "：" + intro[offset:offset + 112],
                    "metadata": {"courseId": course.id, "title": course.name},
                })
                if offset + 112 >= len(intro):
                    break
    return records


def _published_snapshot(sessions) -> Snapshot | None:
    store = KbIndexStore(session_factory=sessions)
    version = store.active_version("sales")
    if not version or not version["chunkCount"]:
        return None
    encoder = get_embedder(version["modelName"], allow_download=False)
    if encoder.dim != version["dim"]:
        raise ValueError("销售资料库模型维度不匹配")

    def read():
        index = store.load_index("sales")
        if (not index or index.version_id != version["versionId"] or index.model_name != encoder.model_name
                or index.dim != encoder.dim or len(index.chunks) != version["chunkCount"]):
            raise ValueError("销售资料库发布版本已变更或索引不完整")
        return index.chunks, index.embeddings

    revision = _revision(encoder.model_name, [version["versionId"], version["versionNo"]])
    return Snapshot(f"sales_kb_d{encoder.dim}", revision, version["chunkCount"], encoder, read)


class SalesVectors:
    """独立于后台的销售检索实现，按语料版本幂等同步，再由 Milvus 做 COSINE 搜索。"""

    def __init__(self, client: httpx.Client, sessions=None) -> None:
        self._client = client
        self._sessions = sessions
        self._ready: dict[str, str] = {}
        self._lock = Lock()

    def _snapshot(self, collection: str) -> Snapshot | None:
        if collection == "sales_kb":
            return _published_snapshot(self._sessions or get_session_factory())
        if collection == "sales_faq":
            rows = [
                {"text": text, "metadata": {"title": title}}
                for title, scope in canonical_topics().items() for text in (title, title + scope)
            ]
        elif collection == "sales_courses":
            rows = _course_records(self._sessions or get_session_factory())
        else:
            raise ValueError("仅支持销售集合")
        if not rows:
            return None
        encoder = get_embedder(get_settings().kb_embedding_model, allow_download=False)
        return Snapshot(f"{collection}_d{encoder.dim}", _revision(encoder.model_name, rows),
                        len(rows), encoder, lambda: (rows, None))

    def _call(self, action: str, snapshot: Snapshot, **params):
        response = self._client.post(
            f"/v2/vectordb/{action}", json={"collectionName": snapshot.collection, **params},
        )
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict) or result.get("code") != 0:
            raise RuntimeError(f"Milvus {action} 失败")
        return result["data"]

    def _count(self, snapshot: Snapshot) -> int:
        rows = self._call("entities/query", snapshot, filter=f'revision == "{snapshot.revision}"',
                          outputFields=["count(*)"], consistencyLevel="Strong")
        return int(rows[0]["count(*)"])

    def _sync(self, snapshot: Snapshot) -> None:
        if not self._call("collections/has", snapshot)["has"]:
            self._call(
                "collections/create", snapshot, dimension=snapshot.encoder.dim, metricType="COSINE",
                idType="VarChar", autoId=False, params={"max_length": "64", "consistencyLevel": "Strong"},
            )
        self._call("collections/load", snapshot)
        if self._count(snapshot) == snapshot.count:
            return
        records, vectors = snapshot.read()
        for start in range(0, snapshot.count, _BATCH):
            batch = records[start:start + _BATCH]
            embeddings = (vectors[start:start + _BATCH].tolist() if vectors is not None
                          else snapshot.encoder.encode([row["text"] for row in batch]))
            data = []
            for offset, (row, vector) in enumerate(zip(batch, embeddings, strict=True)):
                if len(vector) != snapshot.encoder.dim or not all(map(math.isfinite, vector)):
                    raise ValueError("向量无效")
                data.append({
                    "id": f"{snapshot.revision}_{start + offset}", "revision": snapshot.revision,
                    "vector": vector, "text": row["text"], "metadata": row["metadata"],
                })
            self._call("entities/upsert", snapshot, data=data)
        if self._count(snapshot) != snapshot.count:
            raise RuntimeError("Milvus 销售索引数量校验失败")

    def sync(self, collection: str, *, verify: bool = True) -> Snapshot | None:
        snapshot = self._snapshot(collection)
        if snapshot:
            with self._lock:
                if verify or self._ready.get(collection) != snapshot.revision:
                    self._sync(snapshot)
                    self._ready[collection] = snapshot.revision
        return snapshot

    def search(
        self, query: str, top_k: int, collection: str, threshold: float | None = None,
    ) -> list[dict]:
        text = redact_contacts(query).strip()
        if not text or top_k <= 0 or collection not in COLLECTIONS:
            return []
        try:
            snapshot = self.sync(collection, verify=False)
            if not snapshot:
                _LOG.error("event=sales_vectors_no_active_data", collection=collection)
                return []
            vector, = snapshot.encoder.encode([text])
            rows = self._call(
                "entities/search", snapshot, data=[vector], annsField="vector",
                filter=f'revision == "{snapshot.revision}"', limit=min(snapshot.count, top_k),
                outputFields=["text", "metadata"], consistencyLevel="Strong",
            )
            hits = []
            for row in rows:
                score = float(row["distance"])
                metadata = row["metadata"]
                if not isinstance(metadata, dict) or not math.isfinite(score):
                    continue
                if collection == "sales_faq" and metadata.get("title") not in canonical_topics():
                    continue
                if threshold is None or score >= threshold:
                    hits.append({"score": score, "text": row["text"], "metadata": metadata})
            return hits
        except (httpx.HTTPError, SQLAlchemyError, ImportError, OSError, RuntimeError, ValueError,
                TypeError, LookupError) as error:
            with self._lock:
                self._ready.pop(collection, None)
            _LOG.error("event=sales_vectors_unavailable", collection=collection,
                       error_type=type(error).__name__)
            return []


@lru_cache(maxsize=1)
def get_sales_vectors() -> SalesVectors:
    token = os.getenv("SALES_MILVUS_TOKEN")
    client = httpx.Client(
        base_url=os.getenv("SALES_MILVUS_URL", "http://127.0.0.1:19532"),
        headers={"Authorization": f"Bearer {token}"} if token else {},
        timeout=httpx.Timeout(15, connect=1), trust_env=False,
    )
    return SalesVectors(client)
