"""Milvus 客户端封装（可选向量库底座，D-12）。

只做三件事：建集合、写入向量、检索向量。
**不包含任何业务口径**（集合名、版本语义、阈值都在上层）。

为什么用 pymilvus 而不是直接写 gRPC：
- pymilvus 是 Milvus 官方客户端，Milvus Lite 与完整版 Milvus 用同一套 API；
- 将来把 Milvus Lite 换成真正的 Milvus 服务，只需改 URI，业务代码一行不动。

为什么用 IP（内积）而不是 COSINE：
- 本项目的 embedder 输出**已归一化**，内积 == 余弦相似度；
- 实测（Milvus Lite 3.2.2）：IP 的打分与 numpy 点积逐位一致，
  而 Milvus 的 COSINE 会把分数折算到 [0,1] 区间，
  会让后台配置的 0.35 / 0.45 阈值口径整体漂移。
  因此统一用 IP，保证与本地 .npy 实现的得分完全可比。

pymilvus 是**按需导入**：没装 pymilvus 的环境（本地开发、单元测试）
import 本模块不会失败，只在真正要用向量库时才报错。
"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any

from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 向量度量：内积（等价于余弦，因为向量已归一化）
METRIC_IP = "IP"

#: 主键与各文本字段的长度上限（字节）
CHUNK_ID_MAX_LENGTH = 64
TEXT_MAX_LENGTH = 65535
TITLE_MAX_LENGTH = 1024
HEADING_PATH_MAX_LENGTH = 2048
ID_MAX_LENGTH = 64
KB_TYPE_MAX_LENGTH = 16


class MilvusUnavailableError(RuntimeError):
    """Milvus 不可用（未安装 pymilvus / 连不上 / 集合不可用）。"""


def _import_pymilvus() -> tuple[Any, Any]:
    """按需导入 pymilvus；没装就抛可读异常（不拖垮整个进程启动）。"""
    try:
        from pymilvus import DataType, MilvusClient
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的显式失败
        raise MilvusUnavailableError(
            "未安装 pymilvus，无法使用 Milvus 向量库"
        ) from exc
    return MilvusClient, DataType


def chunk_row(chunk: dict[str, Any], vector: list[float]) -> dict[str, Any]:
    """切片 + 向量 -> Milvus 行（单条 schema 的字段口径在这里唯一定义）。"""
    page_no = chunk.get("pageNo")
    return {
        "chunk_id": str(chunk.get("chunkId") or ""),
        "vector": list(vector),
        "text": str(chunk.get("text") or ""),
        "title": str(chunk.get("title") or ""),
        "heading_path": str(chunk.get("headingPath") or ""),
        "document_id": str(chunk.get("documentId") or ""),
        "chapter_id": str(chunk.get("chapterId") or ""),
        # page_no 用 0 表示「无页码」：Milvus Lite 的标量字段不支持 null
        "page_no": int(page_no) if page_no is not None else 0,
        "seq": int(chunk.get("seq") or 0),
        "kb_type": str(chunk.get("kbType") or ""),
    }


def build_schema(dim: int) -> Any:
    """建库用的 schema（字段口径与 chunk_row 严格对应）。"""
    milvus_client_cls, data_type = _import_pymilvus()
    schema = milvus_client_cls.create_schema(auto_id=False, enable_dynamic_field=True)
    schema.add_field(
        "chunk_id", data_type.VARCHAR, is_primary=True, max_length=CHUNK_ID_MAX_LENGTH
    )
    schema.add_field("vector", data_type.FLOAT_VECTOR, dim=int(dim))
    schema.add_field("text", data_type.VARCHAR, max_length=TEXT_MAX_LENGTH)
    schema.add_field("title", data_type.VARCHAR, max_length=TITLE_MAX_LENGTH)
    schema.add_field("heading_path", data_type.VARCHAR, max_length=HEADING_PATH_MAX_LENGTH)
    schema.add_field("document_id", data_type.VARCHAR, max_length=ID_MAX_LENGTH)
    schema.add_field("chapter_id", data_type.VARCHAR, max_length=ID_MAX_LENGTH)
    schema.add_field("page_no", data_type.INT64)
    schema.add_field("seq", data_type.INT64)
    schema.add_field("kb_type", data_type.VARCHAR, max_length=KB_TYPE_MAX_LENGTH)
    return schema


def build_index_params() -> Any:
    """索引参数：向量列用 AUTOINDEX + IP。"""
    milvus_client_cls, _ = _import_pymilvus()
    params = milvus_client_cls.prepare_index_params()
    params.add_index(field_name="vector", index_type="AUTOINDEX", metric_type=METRIC_IP)
    return params


class MilvusVectorStore:
    """Milvus 集合的读写封装。

    线程安全：client 懒加载 + 锁保护。
    集合必须 **load** 之后才能检索 —— 服务重启后集合会回到 released 状态，
    直接 search 会报 101（released），这里在检索前保证集合已加载。
    """

    #: 单次 upsert 的行数上限（分批写，避免一次提交过大）
    UPSERT_BATCH = 500

    def __init__(
        self,
        uri: str,
        *,
        token: str | None = None,
        timeout: float = 60.0,
        client: Any | None = None,
        schema_factory: Any | None = None,
        index_params_factory: Any | None = None,
    ) -> None:
        self._uri = uri
        self._token = token
        self._timeout = timeout
        self._client = client
        # schema / 索引参数默认走 pymilvus；测试可注入假实现，
        # 于是单元测试不需要安装 pymilvus、也不连任何服务。
        self._schema_factory = schema_factory or build_schema
        self._index_params_factory = index_params_factory or build_index_params
        self._lock = threading.Lock()
        self._loaded: set[str] = set()

    @property
    def client(self) -> Any:
        """取（并缓存）Milvus 客户端。"""
        if self._client is None:
            with self._lock:
                if self._client is None:
                    milvus_client_cls, _ = _import_pymilvus()
                    kwargs: dict[str, Any] = {"uri": self._uri, "timeout": self._timeout}
                    if self._token:
                        kwargs["token"] = self._token
                    self._client = milvus_client_cls(**kwargs)
        return self._client

    # ------------------------------------------------------------------
    # 集合
    # ------------------------------------------------------------------
    def collection_exists(self, name: str) -> bool:
        return bool(self.client.has_collection(collection_name=name))

    def list_collections(self) -> list[str]:
        return list(self.client.list_collections())

    def create_collection(self, name: str, dim: int) -> None:
        """建集合（已存在则跳过）。"""
        if self.collection_exists(name):
            return
        self.client.create_collection(
            collection_name=name,
            schema=self._schema_factory(dim),
            index_params=self._index_params_factory(),
        )

    def recreate_collection(self, name: str, dim: int) -> None:
        """重建集合（丢弃同名残留）。

        版本号在 DB 里被占用前可能复用（上一次建库失败、版本行没落库），
        这时同名集合里可能留着半截数据，直接复用会掺进脏数据。
        这个集合还没生效过，删掉重建是安全的。
        """
        self.drop_collection(name)
        self.create_collection(name, dim)

    def drop_collection(self, name: str) -> None:
        if self.collection_exists(name):
            self.client.drop_collection(collection_name=name)
            with self._lock:
                self._loaded.discard(name)

    def load_collection(self, name: str) -> None:
        """加载集合到内存（检索前置条件）。"""
        self.client.load_collection(collection_name=name)
        with self._lock:
            self._loaded.add(name)

    def _ensure_loaded(self, name: str) -> None:
        with self._lock:
            loaded = name in self._loaded
        if not loaded:
            self.load_collection(name)

    def row_count(self, name: str) -> int:
        stats = self.client.get_collection_stats(collection_name=name)
        return int(stats.get("row_count") or 0)

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------
    def upsert(self, name: str, rows: list[dict[str, Any]]) -> int:
        """分批写入向量（同一 chunk_id 会被覆盖，写入是幂等的）。"""
        if not rows:
            return 0
        written = 0
        for start in range(0, len(rows), self.UPSERT_BATCH):
            batch = rows[start : start + self.UPSERT_BATCH]
            self.client.upsert(collection_name=name, data=batch)
            written += len(batch)
        return written

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------
    def search(
        self,
        name: str,
        vector: list[float],
        top_k: int,
        output_fields: list[str],
    ) -> list[dict[str, Any]]:
        """向量检索；返回 Milvus 原始命中列表。"""
        self._ensure_loaded(name)
        try:
            result = self.client.search(
                collection_name=name,
                data=[list(vector)],
                limit=int(top_k),
                output_fields=list(output_fields),
            )
        except Exception as exc:  # noqa: BLE001 - 集合可能因重启回到 released
            if not self._reload_and_retry(name, exc):
                raise
            result = self.client.search(
                collection_name=name,
                data=[list(vector)],
                limit=int(top_k),
                output_fields=list(output_fields),
            )
        hits: list[dict[str, Any]] = []
        for row in result or []:
            for hit in row or []:
                hits.append(dict(hit))
        return hits

    def _reload_and_retry(self, name: str, exc: Exception) -> bool:
        """服务端重启后集合会 released：重新 load 一次再重试。"""
        message = str(exc)
        if "released" not in message and "101" not in message:
            return False
        logger.warning("event=milvus_collection_reload", collection=name)
        with self._lock:
            self._loaded.discard(name)
        self.load_collection(name)
        return True


@lru_cache(maxsize=4)
def get_milvus_store(
    uri: str,
    token: str | None = None,
    timeout: float = 60.0,
) -> MilvusVectorStore:
    """进程内共享的 Milvus 客户端（读写两侧共用一条连接与加载状态）。

    按 (uri, token, timeout) 缓存：换地址就是另一个实例，
    不会拿到指向旧服务的客户端。
    """
    return MilvusVectorStore(uri, token=token, timeout=timeout)
