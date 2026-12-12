"""Milvus 向量库底座的单元测试。

红线（AGENTS.md §7）：测试不依赖网络、不依赖真实服务。
这里用**假 pymilvus 客户端**顶替 MilvusClient：
- 不装 pymilvus 也能跑（pymilvus 是懒导入的）；
- 不连任何 Milvus 服务；
- 打分用手写点积，与被测代码的期望一一对应。

要钉住的行为：
- 集合名按版本隔离（sales_kb_v3），版本切换即换集合；
- 检索返回 text / score / metadata，metadata 含 chapterId / title / headingPath；
- 阈值过滤与本地实现口径一致；
- 索引不可用时**显式空检索**，不静默降级；
- 服务重启后集合回到 released：自动重新 load 再检索。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from shared.infrastructure.retrieval.kb_versions import (
    COLLECTION_BY_KB_TYPE,
    KB_TYPE_BY_COLLECTION,
    milvus_collection_name,
)
from shared.infrastructure.retrieval.milvus_client import (
    MilvusVectorStore,
    chunk_row,
)
from shared.infrastructure.retrieval.milvus_impl import MilvusRetrievalImpl


# ----------------------------------------------------------------------
# 假 pymilvus 客户端
# ----------------------------------------------------------------------
class _FakeMilvusClient:
    """够用的 MilvusClient 替身：集合 / 写入 / 检索 / 状态。"""

    def __init__(self) -> None:
        self.collections: dict[str, list[dict[str, Any]]] = {}
        self.loaded: set[str] = set()
        self.search_calls: list[dict[str, Any]] = []
        self.upsert_calls: list[dict[str, Any]] = []
        self.fail_next_search_with: Exception | None = None

    def has_collection(self, collection_name: str) -> bool:
        return collection_name in self.collections

    def list_collections(self) -> list[str]:
        return list(self.collections)

    def create_collection(self, collection_name: str, **kwargs: Any) -> None:
        self.collections.setdefault(collection_name, [])

    def drop_collection(self, collection_name: str) -> None:
        self.collections.pop(collection_name, None)
        self.loaded.discard(collection_name)

    def load_collection(self, collection_name: str) -> None:
        if collection_name in self.collections:
            self.loaded.add(collection_name)

    def get_collection_stats(self, collection_name: str) -> dict[str, int]:
        return {"row_count": len(self.collections.get(collection_name, []))}

    def upsert(self, collection_name: str, data: list[dict[str, Any]]) -> dict[str, int]:
        self.upsert_calls.append({"collection": collection_name, "rows": list(data)})
        rows = self.collections.setdefault(collection_name, [])
        index = {row["chunk_id"]: row for row in rows}
        for row in data:
            index[row["chunk_id"]] = row
        self.collections[collection_name] = list(index.values())
        return {"upsert_count": len(data)}

    def search(
        self,
        collection_name: str,
        data: list[list[float]],
        limit: int,
        output_fields: list[str],
    ) -> list[list[dict[str, Any]]]:
        if self.fail_next_search_with is not None:
            error = self.fail_next_search_with
            self.fail_next_search_with = None
            raise error
        if collection_name not in self.loaded:
            raise RuntimeError(
                f"Collection '{collection_name}' is in state 'released'; "
                "call load() before search/get/query"
            )
        query = data[0]
        self.search_calls.append(
            {"collection": collection_name, "query": list(query), "limit": limit}
        )
        hits: list[dict[str, Any]] = []
        for row in self.collections.get(collection_name, []):
            score = sum(a * b for a, b in zip(query, row["vector"], strict=True))
            entity = {name: row.get(name) for name in output_fields if name in row}
            hits.append({"id": row.get("chunk_id"), "distance": score, "entity": entity})
        hits.sort(key=lambda item: item["distance"], reverse=True)
        return [hits[:limit]]


class _FakeEmbedder:
    """确定性假 embedder（不依赖模型权重）。

    固定返回单位向量 [1,0,0,0]：与真实的「归一化向量」口径一致，
    于是检索得分就是余弦相似度（0~1），阈值语义与线上一致。
    """

    model_name = "fake-embedder"
    dim = 4

    def encode(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


class _FakeSession:
    def __init__(self, version: Any) -> None:
        self._version = version

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def scalars(self, statement: Any) -> _FakeSession:
        return self

    def first(self) -> Any:
        return self._version


class _FakeFactory:
    def __init__(self, version: Any) -> None:
        self._version = version

    def __call__(self) -> _FakeSession:
        return _FakeSession(self._version)


def _version(kb_type: str = "sales", version_no: int = 3, dim: int = 4) -> SimpleNamespace:
    return SimpleNamespace(
        id="kbi_000000000001",
        kb_type=kb_type,
        version_no=version_no,
        index_dir=f"data/kb/{kb_type}/index/{version_no}",
        model_name="fake-embedder",
        dim=dim,
        chunk_count=2,
        doc_count=1,
        build_seconds=0.5,
        is_active=True,
        built_at=None,
    )


def _store(client: _FakeMilvusClient) -> MilvusVectorStore:
    return MilvusVectorStore(
        "http://milvus:19530",
        client=client,
        schema_factory=lambda dim: {"dim": dim},
        index_params_factory=lambda: {"metric": "IP"},
    )


# ----------------------------------------------------------------------
# 集合命名
# ----------------------------------------------------------------------
def test_collection_name_is_versioned():
    """每个版本一个物理集合：版本切换即换集合，不需要清理旧数据。"""
    assert milvus_collection_name("sales", 3) == "sales_kb_v3"
    assert milvus_collection_name("teaching", 1) == "teaching_kb_v1"


def test_logical_collection_names_unchanged():
    """D-19 冻结的两个逻辑集合名不受影响（对外契约不变）。"""
    assert COLLECTION_BY_KB_TYPE == {"sales": "sales_kb", "teaching": "teaching_kb"}
    assert KB_TYPE_BY_COLLECTION == {"sales_kb": "sales", "teaching_kb": "teaching"}


# ----------------------------------------------------------------------
# 行映射
# ----------------------------------------------------------------------
def test_chunk_row_maps_metadata_fields():
    """切片 -> Milvus 行：metadata 需要的字段一个不能少。"""
    row = chunk_row(
        {
            "chunkId": "kbc_000000000001",
            "documentId": "kbd_000000000001",
            "kbType": "sales",
            "title": "课程介绍",
            "headingPath": "第一章 / 概述",
            "chapterId": "chapter-1",
            "pageNo": 3,
            "seq": 7,
            "text": "正文内容",
        },
        [0.1, 0.2, 0.3, 0.4],
    )

    assert row["chunk_id"] == "kbc_000000000001"
    assert row["document_id"] == "kbd_000000000001"
    assert row["title"] == "课程介绍"
    assert row["heading_path"] == "第一章 / 概述"
    assert row["chapter_id"] == "chapter-1"
    assert row["page_no"] == 3
    assert row["seq"] == 7
    assert row["text"] == "正文内容"
    assert row["vector"] == [0.1, 0.2, 0.3, 0.4]


def test_chunk_row_uses_zero_for_missing_page():
    """没有页码时写 0：Milvus 标量字段不支持 null，读时再还原成 None。"""
    row = chunk_row({"chunkId": "kbc_x", "text": "正文"}, [0.0] * 4)
    assert row["page_no"] == 0


# ----------------------------------------------------------------------
# 存储封装
# ----------------------------------------------------------------------
def test_store_creates_upserts_and_counts():
    client = _FakeMilvusClient()
    store = _store(client)

    store.recreate_collection("sales_kb_v3", 4)
    assert client.has_collection("sales_kb_v3")

    rows = [
        chunk_row({"chunkId": "kbc_1", "text": "甲"}, [1.0, 0.0, 0.0, 0.0]),
        chunk_row({"chunkId": "kbc_2", "text": "乙"}, [0.0, 1.0, 0.0, 0.0]),
    ]
    assert store.upsert("sales_kb_v3", rows) == 2
    assert store.row_count("sales_kb_v3") == 2


def test_store_recreate_drops_stale_rows():
    """重建集合要清掉上一次失败建库留下的半截数据。"""
    client = _FakeMilvusClient()
    store = _store(client)

    store.create_collection("sales_kb_v3", 4)
    store.upsert("sales_kb_v3", [chunk_row({"chunkId": "old", "text": "旧"}, [1.0] * 4)])
    store.recreate_collection("sales_kb_v3", 4)

    assert store.row_count("sales_kb_v3") == 0


def test_store_upsert_is_batched():
    """大批量写入要分批提交，避免一次提交过大。"""
    client = _FakeMilvusClient()
    store = _store(client)
    store.create_collection("sales_kb_v3", 4)
    store.UPSERT_BATCH = 2

    rows = [chunk_row({"chunkId": f"kbc_{i}", "text": "x"}, [1.0] * 4) for i in range(5)]
    store.upsert("sales_kb_v3", rows)

    assert len(client.upsert_calls) == 3
    assert store.row_count("sales_kb_v3") == 5


def test_store_search_reloads_released_collection():
    """服务重启后集合回到 released：自动重新 load 再检索，不该直接失败。"""
    client = _FakeMilvusClient()
    store = _store(client)
    store.create_collection("sales_kb_v3", 4)
    store.upsert("sales_kb_v3", [chunk_row({"chunkId": "kbc_1", "text": "甲"}, [1.0] * 4)])
    store.load_collection("sales_kb_v3")

    client.fail_next_search_with = RuntimeError(
        "Collection 'sales_kb_v3' is in state 'released'; call load() before search"
    )
    hits = store.search("sales_kb_v3", [1.0, 0.0, 0.0, 0.0], 3, ["text"])

    assert len(hits) == 1
    assert hits[0]["entity"]["text"] == "甲"


def test_store_search_reraises_unrelated_errors():
    """不是 released 的错误要原样抛出（不吞异常、不假装成功）。"""
    client = _FakeMilvusClient()
    store = _store(client)
    store.create_collection("sales_kb_v3", 4)
    store.load_collection("sales_kb_v3")

    client.fail_next_search_with = ValueError("连接被重置")
    try:
        store.search("sales_kb_v3", [1.0, 0.0, 0.0, 0.0], 3, ["text"])
    except ValueError as error:
        assert "连接被重置" in str(error)
    else:
        raise AssertionError("非 released 的异常不应被吞掉")


# ----------------------------------------------------------------------
# 检索实现
# ----------------------------------------------------------------------
def _impl(client: _FakeMilvusClient, version: Any) -> MilvusRetrievalImpl:
    return MilvusRetrievalImpl(
        session_factory=_FakeFactory(version),
        embedder=_FakeEmbedder(),
        store=_store(client),
        uri="http://milvus:19530",
    )


def _seed(client: _FakeMilvusClient) -> None:
    store = _store(client)
    store.create_collection("sales_kb_v3", 4)
    store.upsert(
        "sales_kb_v3",
        [
            chunk_row(
                {
                    "chunkId": "kbc_1",
                    "documentId": "kbd_1",
                    "kbType": "sales",
                    "title": "课程介绍",
                    "headingPath": "第一章",
                    "chapterId": "chapter-1",
                    "pageNo": 2,
                    "seq": 0,
                    "text": "甲文档正文",
                },
                [0.8, 0.6, 0.0, 0.0],
            ),
            chunk_row(
                {
                    "chunkId": "kbc_2",
                    "documentId": "kbd_2",
                    "kbType": "sales",
                    "title": "其他资料",
                    "headingPath": "",
                    "chapterId": "",
                    "pageNo": None,
                    "seq": 1,
                    "text": "乙文档正文",
                },
                [0.6, 0.8, 0.0, 0.0],
            ),
        ],
    )


def test_search_returns_text_score_and_metadata():
    """检索结果口径与本地实现一致：text / score / metadata。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    hits = impl.search("甲", 5, "sales_kb")

    assert len(hits) == 2
    best = hits[0]
    assert best["text"] == "甲文档正文"
    assert best["score"] == 0.8
    metadata = best["metadata"]
    assert metadata["chunkId"] == "kbc_1"
    assert metadata["documentId"] == "kbd_1"
    assert metadata["title"] == "课程介绍"
    assert metadata["headingPath"] == "第一章"
    assert metadata["chapterId"] == "chapter-1"
    assert metadata["pageNo"] == 2


def test_search_restores_missing_page_as_none():
    """没有页码的切片，metadata 里 pageNo 应为 None（不是 0）。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    hits = impl.search("乙", 5, "sales_kb")
    second = next(hit for hit in hits if hit["text"] == "乙文档正文")

    assert second["metadata"]["pageNo"] is None


def test_search_applies_threshold():
    """阈值过滤：低于阈值的片段不返回（口径与本地实现一致）。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    assert len(impl.search("甲", 5, "sales_kb", threshold=0.7)) == 1
    assert len(impl.search("甲", 5, "sales_kb", threshold=0.5)) == 2


def test_search_raw_keeps_flat_fields():
    """search_raw 额外给出扁平字段（后台检索测试页要用）。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    hits = impl.search_raw("甲", 5, "sales_kb")

    assert hits[0]["chunkId"] == "kbc_1"
    assert hits[0]["documentId"] == "kbd_1"
    assert hits[0]["title"] == "课程介绍"
    assert hits[0]["headingPath"] == "第一章"
    assert hits[0]["pageNo"] == 2


def test_search_unknown_collection_returns_empty():
    """集合名不认识时显式空检索，不抛异常也不乱检索别的语料。"""
    client = _FakeMilvusClient()
    impl = _impl(client, _version())

    assert impl.search("甲", 5, "unknown_kb") == []


def test_search_without_active_version_returns_empty():
    """没有生效版本时显式空检索（不退回别的版本或别的语料）。"""
    client = _FakeMilvusClient()
    impl = _impl(client, None)

    assert impl.search("甲", 5, "sales_kb") == []
    assert impl.active_version_no("sales") is None


def test_search_when_collection_missing_returns_empty():
    """集合不存在时显式空检索。"""
    client = _FakeMilvusClient()
    impl = _impl(client, _version())

    assert impl.search("甲", 5, "sales_kb") == []


def test_search_with_broken_embedder_returns_empty():
    """embedding 失败要显式空检索（不返回上一轮的结果）。"""
    client = _FakeMilvusClient()
    _seed(client)

    class _BrokenEmbedder:
        model_name = "fake-embedder"
        dim = 4

        def encode(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("模型炸了")

    impl = MilvusRetrievalImpl(
        session_factory=_FakeFactory(_version()),
        embedder=_BrokenEmbedder(),
        store=_store(client),
    )

    assert impl.search("甲", 5, "sales_kb") == []


def test_active_index_status_reports_collection_state():
    """索引健康：集合在且有数据 -> 可用；集合缺失 -> 不可用并说明原因。"""
    client = _FakeMilvusClient()
    impl = _impl(client, _version())

    missing = impl.active_index_status("sales")
    assert missing["available"] is False
    assert missing["reason"] == "index_missing"
    assert missing["versionNo"] == 3

    _seed(client)
    ready = impl.active_index_status("sales")
    assert ready["available"] is True
    assert ready["reason"] is None
    assert ready["chunkCount"] == 2


def test_version_index_status_reports_missing_collection():
    """回滚前校验：集合没建过（老版本是本地 .npy 建的）-> 不可用。"""
    client = _FakeMilvusClient()
    impl = _impl(client, _version())

    status = impl.version_index_status("sales", 1)

    assert status["available"] is False
    assert status["reason"] == "index_missing"
    assert status["versionNo"] == 1


def test_version_index_status_reports_ready_collection():
    """集合在且有数据 -> 可用（回滚允许）。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    status = impl.version_index_status("sales", 3)

    assert status["available"] is True
    assert status["reason"] is None
    assert status["chunkCount"] == 2


def test_version_index_status_reports_empty_collection():
    """集合在但里面没数据：切过去也是查不到，同样算不可用。"""
    client = _FakeMilvusClient()
    client.create_collection("sales_kb_v9")
    impl = _impl(client, _version())

    status = impl.version_index_status("sales", 9)

    assert status["available"] is False
    assert status["reason"] == "index_empty"


def test_active_index_status_without_version():
    """没有生效版本时索引不可用，原因是 no_active_version。"""
    client = _FakeMilvusClient()
    impl = _impl(client, None)

    status = impl.active_index_status("sales")

    assert status["available"] is False
    assert status["reason"] == "no_active_version"
    assert status["versionNo"] is None


def test_probe_index_shape():
    """探测接口的字段口径固定（调试台按这几个字段渲染）。"""
    client = _FakeMilvusClient()
    _seed(client)
    impl = _impl(client, _version())

    probe = impl.probe_index("sales")

    assert probe == {
        "available": True,
        "reason": None,
        "activeVersionNo": 3,
        "chunkCount": 2,
    }


def test_active_version_payload():
    """生效版本元信息与本地实现同构。"""
    client = _FakeMilvusClient()
    impl = _impl(client, _version())

    payload = impl.active_version("sales")

    assert payload is not None
    assert payload["versionNo"] == 3
    assert payload["modelName"] == "fake-embedder"
    assert payload["dim"] == 4
    assert payload["isActive"] is True

# ----------------------------------------------------------------------
# 超时配置透传
# ----------------------------------------------------------------------
def test_timeout_is_passed_to_milvus_client(monkeypatch):
    """配置里的 MILVUS_TIMEOUT 必须真的传到 Milvus 客户端。

    配了不生效是最隐蔽的一种坏：连接卡住时会一直挂着，
    请求线程被拖死，而日志里看不出任何异常。
    """
    import shared.infrastructure.retrieval.milvus_impl as impl_mod

    captured: dict[str, Any] = {}

    class _RecordingStore:
        def __init__(self, uri: str, token: str | None, timeout: float) -> None:
            captured["uri"] = uri
            captured["token"] = token
            captured["timeout"] = timeout

    monkeypatch.setattr(impl_mod, "get_milvus_store", _RecordingStore)

    impl = MilvusRetrievalImpl(
        session_factory=_FakeFactory(_version()),
        uri="http://milvus:19530",
        token="secret-token",
        timeout=12.5,
    )
    impl._get_store()

    assert captured["uri"] == "http://milvus:19530"
    assert captured["token"] == "secret-token"
    assert captured["timeout"] == 12.5
