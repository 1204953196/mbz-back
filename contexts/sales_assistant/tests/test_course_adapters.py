"""D4 课程端口的本地与 HTTP 契约。"""

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from contexts.sales_assistant.infrastructure.course_api import (
    HttpCourseApiAdapter, LocalCourseApiAdapter, open_course_api,
)
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.db.models.courses import Course


def test_local_tree_and_courses_use_both_ids():
    engine = create_engine("sqlite://")
    Course.__table__.create(engine)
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
    engine.dispose()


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


def test_factory_defaults_to_local_and_accepts_http_transport(tmp_path):
    url = f"sqlite:///{(tmp_path / 'courses.db').as_posix()}"
    engine = create_engine(url)
    Course.__table__.create(engine)
    engine.dispose()
    with open_course_api(database_url=url) as local:
        assert isinstance(local, LocalCourseApiAdapter)
        assert local.get_all_subject() == []
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=[]))
    with open_course_api("http", base_url="https://courses.example", transport=transport) as remote:
        assert isinstance(remote, HttpCourseApiAdapter)
        assert remote.get_front_course_list("a", "b") == []
    with pytest.raises(ValueError, match="课程服务地址"), open_course_api("http"):
        pass
