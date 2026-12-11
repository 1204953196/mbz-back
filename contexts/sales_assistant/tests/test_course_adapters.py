"""D4 课程端口的本地与 HTTP 契约。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from api.main import create_app
from contexts.sales_assistant.infrastructure.course_api import (
    HttpCourseApiAdapter,
    LocalCourseApiAdapter,
    open_course_api,
)
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.courses import Course


def test_local_tree_and_courses_use_both_ids(sales_db):
    engine = sales_db
    sessions = sessionmaker(engine)
    with sessions.begin() as session:
        for primary in ("a", "b"):
            session.add(Course(id="cou_" + primary, name=primary, subject_id=primary, subject_name=primary,
                               sub_subject_id="same", sub_subject_name="方向", duration_minutes=96))
    adapter = LocalCourseApiAdapter(sessions)
    assert [s["subjectId"] for s in adapter.get_all_subject()] == ["a", "b"]
    assert adapter.get_front_course_list("a", "same") == [
        {"courseId": "cou_a", "courseName": "a", "durationMinutes": 96, "coverUrl": None, "intro": None}
    ]
    assert adapter.get_front_course_list("a", "other") == []


def test_http_paths_mapping_cache_expiry_and_no_course_cache():
    calls = []
    now = [0.]
    tree = [{"subjectId": "a", "subjectName": "后端", "children": [
        {"subSubjectId": "b", "subSubjectName": "Go", "extra": 1}]}]
    course = {"courseId": "c", "courseName": "Go", "durationMinutes": 96, "coverUrl": None, "intro": None}

    def handle(request):
        calls.append(request.url.path)
        if request.url.path == "/v1/getAllSubject":
            return httpx.Response(200, json=tree)
        assert request.url.path == "/v1/getFrontCourseList"
        assert dict(request.url.params) == {"subjectId": "a", "subSubjectId": "b"}
        rows = [dict(course, unrelated=True)] if calls.count(request.url.path) == 1 else []
        return httpx.Response(200, json=rows)

    transport = httpx.MockTransport(handle)
    with httpx.Client(base_url="https://courses.example/v1/", transport=transport) as client:
        adapter = HttpCourseApiAdapter(client, cache_ttl=5, clock=lambda: now[0])
        adapter.get_all_subject()[0]["children"].clear()
        assert adapter.get_all_subject()[0]["children"] == [{"subSubjectId": "b", "subSubjectName": "Go"}]
        assert calls == ["/v1/getAllSubject"]
        now[0] += 5
        adapter.get_all_subject()
        assert len(calls) == 2
        assert adapter.get_front_course_list("a", "b") == [course]
        assert adapter.get_front_course_list("a", "b") == []


@pytest.mark.parametrize("failure", ["timeout", "503", "invalid_json", "wrong_shape"])
def test_http_failure_can_be_retried(failure):
    failures = [failure]

    def handle(request):
        if not failures:
            return httpx.Response(200, json=[])
        errors = failures.pop()
        if errors == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        if errors == "503":
            return httpx.Response(503)
        if errors == "invalid_json":
            return httpx.Response(200, content=b"not json")
        return httpx.Response(200, json=[{"unknown": "shape"}])

    with httpx.Client(base_url="https://courses.example", transport=httpx.MockTransport(handle)) as client:
        adapter = HttpCourseApiAdapter(client)
        with pytest.raises(InternalErrorException, match="重试"):
            adapter.get_all_subject()
        assert adapter.get_all_subject() == []


def test_factory_defaults_to_local_and_accepts_http_transport(sales_db):
    url = sales_db.url.render_as_string(hide_password=False)
    with open_course_api(database_url=url) as local:
        assert isinstance(local, LocalCourseApiAdapter)
        assert local.get_all_subject() == []
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[]))
    with open_course_api("http", base_url="https://courses.example", transport=transport) as remote:
        assert isinstance(remote, HttpCourseApiAdapter)
        assert remote.get_front_course_list("a", "b") == []
    with pytest.raises(ValueError, match="课程服务地址"), open_course_api("http"):
        pass


def test_runtime_http_mode_uses_the_configured_catalog(sales_db, monkeypatch):
    requests = []
    tree = [{"subjectId": "frontend", "subjectName": "前端开发", "children": [
        {"subSubjectId": "vue", "subSubjectName": "Vue 开发"},
    ]}]
    cards = [{"courseId": "remote-01", "courseName": "组件开发"}]

    class CourseHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path)
            requests.append((path.path, parse_qs(path.query)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(tree if path.path.endswith("getAllSubject") else cards).encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), CourseHandler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        monkeypatch.setenv("COURSE_API_MODE", "http")
        monkeypatch.setenv("COURSE_API_BASE_URL", f"http://127.0.0.1:{server.server_port}/catalog/")
        get_settings.cache_clear()
        try:
            with TestClient(create_app()) as client:
                def ask(message):
                    response = client.post("/api/v1/sales/chat", json={
                        "conversationId": "conv_a3420abcd560", "message": message,
                    })
                    assert response.is_success
                    return response.json()["data"]

                assert ask("有哪些课程？")["courses"] == []
                assert ask("前端开发")["subSubject"] is None
                assert ask("Vue 开发")["courses"][0]["courseId"] == "remote-01"
                assert ask("推荐课程")["courses"][0]["courseId"] == "remote-01"
        finally:
            get_settings.cache_clear()
            server.shutdown()
            worker.join()
    assert requests == [
        ("/catalog/getAllSubject", {}),
        ("/catalog/getFrontCourseList", {"subjectId": ["frontend"], "subSubjectId": ["vue"]}),
        ("/catalog/getFrontCourseList", {"subjectId": ["frontend"], "subSubjectId": ["vue"]}),
    ]
