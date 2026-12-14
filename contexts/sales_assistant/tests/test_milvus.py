"""离线验证销售向量建库、版本切换和降级；不调用真实模型或外部服务。"""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import numpy as np
import pytest
from sqlalchemy.orm import Session, sessionmaker

from contexts.sales_assistant.infrastructure import milvus
from contexts.sales_assistant.sync import check_intros, official_intros
from shared.infrastructure.db.models import Course


@pytest.fixture
def server(monkeypatch):
    calls = []
    stored = {}
    encoder = Mock(model_name="test-embedding", dim=2)
    encoder.encode.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    monkeypatch.setattr(milvus, "get_embedder", lambda *args, **kwargs: encoder)

    def handle(request):
        body = json.loads(request.content)
        action = request.url.path.removeprefix("/v2/vectordb/")
        calls.append((action, body))
        name = body["collectionName"]
        if action == "collections/has":
            data = {"has": name in stored}
        elif action == "collections/create":
            assert body["metricType"] == "COSINE" and body["dimension"] == 2
            stored[name] = {}
            data = {}
        elif action == "collections/load":
            data = {}
        elif action == "entities/upsert":
            for item in body["data"]:
                stored[name][item["id"]] = item
            data = {"upsertCount": len(body["data"])}
        else:
            rows = [row for row in stored[name].values()
                    if body["filter"] == f'revision == "{row["revision"]}"']
            if action == "entities/query":
                data = [{"count(*)": len(rows)}]
            else:
                assert action == "entities/search"
                assert body["data"] == [[1.0, 0.0]] and body["annsField"] == "vector"
                data = [{**row, "distance": 0.85} for row in rows[:body["limit"]]]
        return httpx.Response(200, json={"code": 0, "data": data})

    with httpx.Client(base_url="http://milvus", transport=httpx.MockTransport(handle)) as client:
        yield client, calls, encoder


def test_restart_reuses_both_faq_vectors_and_never_persists_visitors(server):
    client, calls, encoder = server
    first = milvus.SalesVectors(client).sync("sales_faq")
    assert first.count == 2 * len(milvus.canonical_topics())
    writes = sum(action == "entities/upsert" for action, _ in calls)
    encoder.encode.reset_mock()
    store = milvus.SalesVectors(client)
    result = store.search("开票 13812345678", 1, "sales_faq")
    assert len(result) == 1 and result[0]["metadata"]["title"] in milvus.canonical_topics()
    assert encoder.encode.call_count == 1 and "13812345678" not in str(encoder.encode.call_args)
    assert "13812345678" not in str(calls)
    assert sum(action == "entities/upsert" for action, _ in calls) == writes
    assert store.search("开票", 1, "sales_faq", threshold=0.9) == []
    assert store.search("开票", 1, "teaching_kb") == []


def test_course_refresh_uses_only_current_mysql_description(server, sales_db):
    client, calls, _ = server
    store = milvus.SalesVectors(client, sessionmaker(sales_db))
    with Session(sales_db) as session:
        assert store.search("测试", 1, "sales_courses") == []
        row = Course(id="0000000000000123456", name="课程", intro="部署实战。保证就业。")
        session.add(row)
        session.commit()
        hit, = store.search("部署", 2, "sales_courses")
        assert hit["metadata"]["courseId"] == row.id and "保证" not in hit["text"]
        row.intro = "新的并发实践。"
        session.commit()
        current, = store.search("并发", 2, "sales_courses")
        assert "并发" in current["text"] and "部署" not in current["text"]
        assert sum(action == "entities/upsert" for action, _ in calls) == 2


def test_published_version_isolated_and_rollback_does_not_need_files(server, monkeypatch):
    client, calls, encoder = server
    store = milvus.SalesVectors(client, Mock())
    published = Mock()
    monkeypatch.setattr(milvus, "KbIndexStore", lambda **kwargs: published)
    published.active_version.return_value = None
    assert store.search("寄存", 2, "sales_kb") == [] and not calls
    for version in (1, 2, 1):
        published.active_version.return_value = {
            "versionId": str(version), "versionNo": version, "modelName": encoder.model_name,
            "dim": 2, "chunkCount": 1,
        }
        published.load_index.return_value = SimpleNamespace(
            version_id=str(version), model_name=encoder.model_name, dim=2,
            chunks=[{"text": f"寄存地点{version}", "metadata": {"documentId": f"doc_{version}"}}],
            embeddings=np.asarray([[0.6, 0.8]]),
        )
        hit, = store.search("寄存", 2, "sales_kb")
        assert hit["text"] == f"寄存地点{version}" and hit["metadata"]["documentId"] == f"doc_{version}"
    assert published.load_index.call_count == 2
    assert encoder.encode.call_count == 3
    assert all(body["collectionName"] == "sales_kb_d2" for _, body in calls)
    published.active_version.return_value["dim"] = 9
    assert not store.search("寄存", 1, "sales_kb")


@pytest.mark.parametrize("failure", ["timeout", "error", "incomplete"])
def test_unavailable_or_incomplete_milvus_never_uses_local_vectors(server, monkeypatch, failure):
    client, _, _ = server
    store = milvus.SalesVectors(client)
    if failure == "incomplete":
        monkeypatch.setattr(store, "_count", lambda snapshot: 0)
    elif failure == "error":
        monkeypatch.setattr(client, "post", Mock(return_value=httpx.Response(
            200, request=httpx.Request("POST", "http://milvus"), json={"code": 1100},
        )))
    else:
        monkeypatch.setattr(client, "post", Mock(side_effect=httpx.ConnectTimeout("offline")))
    assert store.search("如何办理入学？", 3, "sales_faq") == []
    assert not store._ready


def test_official_course_paging_and_mysql_comparison(sales_db):
    def handle(request):
        assert request.method == "POST" and json.loads(request.content) == {}
        assert "token" not in request.headers
        page = int(request.url.path.split("/")[-3])
        item = {"id": f"00{page}", "title": "测试", "description": "<p>缓存&nbsp;实战</p>"}
        return httpx.Response(200, json={"code": 20000, "data": {"pages": 2, "total": 2, "items": [item]}})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        entries = official_intros(client)
    assert set(entries) == {"001", "002"}
    with Session(sales_db) as session:
        session.add_all([Course(id=key, name="测试", intro="缓存 实战") for key in entries])
        assert check_intros(session, entries) == 2
        entries["001"] = ("测试", "另一门课")
        with pytest.raises(ValueError, match="001"):
            check_intros(session, entries)
        assert session.get(Course, "001").intro == "缓存 实战"
