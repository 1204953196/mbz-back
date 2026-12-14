"""D4 课程端口的本地与 HTTP 契约。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from contexts.sales_assistant.infrastructure.course_api import (
    HttpCourseApiAdapter,
    LocalCourseApiAdapter,
    open_course_api,
)
from scripts.seed_data import (
    CHAPTER_ID,
    COURSE_ID,
    COURSE_SEED,
    LEGACY_GO_ID,
    prepare_sales_catalog,
    seed_courses,
)
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.chapters import Chapter
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.models.student_courses import StudentCourse


def test_both_startups_can_seed_from_an_empty_mysql_snapshot(sales_db):
    # 保证至少一条课程以外的演练记录也需要首次插入。
    with sales_db.begin() as connection:
        connection.execute(delete(Chapter).where(Chapter.id == CHAPTER_ID))
    with Session(sales_db) as first, Session(sales_db) as second:
        # 两个入口在任一方提交前都读到了空目录。第二个事务随后继续使用旧快照。
        for session in (first, second):
            assert session.scalar(select(Course.id).limit(1)) is None
        assert prepare_sales_catalog(first) == 40
        assert prepare_sales_catalog(second) == 40
        assert second.scalar(select(func.count()).select_from(Course)) == 40
        assert second.get(Chapter, CHAPTER_ID) is not None


def test_legacy_catalog_upgrade_keeps_go_enrollment_and_newer_course_fields(sales_db):
    with Session(sales_db) as session:
        session.add(Course(**{**COURSE_SEED[0], "id": LEGACY_GO_ID, "subject_name": "后端开发"}))
        enrollment = StudentCourse(id="catalog-upgrade", student_id="visitor", course_id=LEGACY_GO_ID)
        session.add(enrollment)
        session.flush()
        seed_courses(session)
        session.expire_all()
        assert enrollment.course_id == COURSE_ID
        assert session.get(Course, COURSE_ID).name == "Go 后端开发实战"
        transformer = session.get(Course, LEGACY_GO_ID)
        assert transformer.name == "第五模块: Transformer热身赛"
        transformer.intro = "导入后的课程更新"
        session.flush()
        seed_courses(session)
        session.expire_all()
        assert transformer.intro == "导入后的课程更新"
        assert session.scalar(select(func.count()).select_from(Course)) == 40


def test_consultation_summaries_match_only_reviewed_course_versions(sales_db):
    adapter = LocalCourseApiAdapter(sessionmaker(sales_db))
    with Session(sales_db) as session:
        prepare_sales_catalog(session)
        course = session.get(Course, LEGACY_GO_ID)
        direction = (course.subject_id, course.sub_subject_id)
        original = course.intro

        def summary():
            cards = adapter.get_front_course_list(*direction)
            return next(card["intro"] for card in cards if card["courseId"] == LEGACY_GO_ID)

        assert "帮你" in original and "帮你" not in summary()
        assert "Transformer" in summary()
        course.intro = "本期开设新的注意力机制专题。"
        session.commit()
        assert summary() == course.intro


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


def test_local_catalog_keeps_unnamed_directions_and_unknown_duration(sales_db):
    sessions = sessionmaker(sales_db)
    with sessions.begin() as session:
        session.add(Course(id="legacy", name="旧目录课程", subject_id="p", sub_subject_id="s"))
    adapter = LocalCourseApiAdapter(sessions)
    assert adapter.get_all_subject() == [{
        "subjectId": "p", "subjectName": "未列名分类 p",
        "children": [{"subSubjectId": "s", "subSubjectName": "未列名方向 s"}],
    }]
    assert adapter.get_front_course_list("p", "s")[0]["durationMinutes"] is None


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


def test_runtime_http_mode_uses_the_configured_catalog(sales_db, monkeypatch, team_app_factory):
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
            with TestClient(team_app_factory()) as client:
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
