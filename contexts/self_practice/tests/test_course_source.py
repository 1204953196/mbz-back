"""在无网络的测试中验证课程平台适配器。"""

import json

import httpx
import pytest

from contexts.self_practice.infrastructure.course_source import (
    DEFAULT_BASE_URL,
    CourseSource,
    IdentityCache,
    MaterialCache,
)
from shared.common.exception.base import InternalErrorException, NotFoundException, UnauthorizedException


def test_materials_reuse_session_and_preserve_ids_and_fields():
    requests = []

    def send(request):
        requests.append(request)
        assert request.headers["token"] == "test-token"
        assert request.method == "POST"
        page = len(requests)
        assert request.url.path == f"/eduvod/video/getFrontVideoList/123/{page}/1"
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": 20000,
                "data": {
                    "current": page,
                    "hasNext": page == 1,
                    "items": [
                        {
                            "id": 2038618714734256130 + page,
                            "courseId": "123",
                            "chapterId": "25",
                            "title": "课件",
                            "duration": 624.811,
                            "courseDocument": "课件正文",
                            "summary": "课程摘要",
                            "videoSourceId": "ignored",
                        }
                    ],
                },
            },
        )

    with httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client:
        rows = CourseSource(client, "test-token").materials("123", page_size=1)
    assert [row.video_id for row in rows] == ["2038618714734256131", "2038618714734256132"]
    assert rows[0].duration_seconds == 624.811
    assert (rows[0].course_document, rows[0].summary) == ("课件正文", "课程摘要")


def test_purchased_courses_uses_expected_request():
    def send(request):
        assert request.url.path == "/eduservice/coursefront/getUsersCourseList/1/8"
        assert json.loads(request.content) == {}
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": 20000,
                "data": {"items": [{"id": "123"}], "pages": 1},
            },
        )

    with httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client:
        assert CourseSource(client, "test-token").purchased_courses() == [{"id": "123"}]


def test_course_title_reads_nested_and_flat_purchased_rows():
    def send(request):
        assert request.url.path == "/eduservice/coursefront/getUsersCourseList/1/8"
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": 20000,
                "data": {
                    "items": [
                        {"courseId": "201", "course": {"id": "201", "title": "第二模块：Pytorch编程"}},
                        {"id": 2033791137406443522, "title": "第九模块：杏林知识图谱"},
                    ],
                    "pages": 1,
                },
            },
        )

    with httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client:
        source = CourseSource(client, "test-token", student_id="88")
        assert source.course_title("88", "201") == "第二模块：Pytorch编程"
        assert source.course_title("88", "2033791137406443522") == "第九模块：杏林知识图谱"
        with pytest.raises(NotFoundException, match="已购课程"):
            source.course_title("88", "999")
        with pytest.raises(UnauthorizedException, match="不一致"):
            source.course_title("99", "201")


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, UnauthorizedException), (403, UnauthorizedException), (503, InternalErrorException)],
)
def test_failure_does_not_retry_or_attempt_login(status, expected):
    paths = []

    def send(request):
        paths.append(request.url.path)
        return httpx.Response(status)

    with (
        httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client,
        pytest.raises(expected),
    ):
        CourseSource(client, "test-token").materials("123")
    assert paths == ["/eduvod/video/getFrontVideoList/123/1/15"]


def test_cached_text_requires_valid_student_on_every_read():
    paths = []

    def send(request):
        paths.append(request.url.path)
        if request.url.path == "/educenter/member/getMemberInfo":
            user_id = "88" if request.headers["token"] == "owner-token" else "99"
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "code": 20000,
                    "data": {"userInfo": {"id": user_id}},
                },
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": 20000,
                "data": {
                    "items": [
                        {
                            "id": "456",
                            "courseId": "123",
                            "chapterId": "25",
                            "duration": 18.25,
                        }
                    ]
                },
            },
        )

    cache = MaterialCache()
    with httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client:
        owner = CourseSource(client, "owner-token", cache)
        assert owner.materials_for("88", "123") == owner.materials_for("88", "123")
        with pytest.raises(UnauthorizedException, match="不一致"):
            CourseSource(client, "other-token", cache).materials_for("88", "123")
    assert paths.count("/educenter/member/getMemberInfo") == 3
    assert paths.count("/eduvod/video/getFrontVideoList/123/1/15") == 1


def test_member_info_maps_auth_and_upstream_failures():
    def unauthorized(request):
        return httpx.Response(401)

    def unavailable(request):
        return httpx.Response(500)

    def invalid_payload(request):
        return httpx.Response(200, json={"success": True, "code": 20000, "data": {}})

    with (
        httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(unauthorized)) as client,
        pytest.raises(UnauthorizedException),
    ):
        CourseSource(client, "token").member_id()
    with (
        httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(unavailable)) as client,
        pytest.raises(InternalErrorException),
    ):
        CourseSource(client, "token").member_id()
    with (
        httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(invalid_payload)) as client,
        pytest.raises(InternalErrorException),
    ):
        CourseSource(client, "token").member_id()


def test_identity_cache_expires_and_does_not_store_raw_token(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("contexts.self_practice.infrastructure.course_source.monotonic", lambda: now[0])
    cache = IdentityCache(ttl_seconds=10)
    cache.put("secret-token", "88")
    assert cache.get("secret-token") == "88"
    assert all(key != "secret-token" for key in cache._rows)
    now[0] = 11
    assert cache.get("secret-token") is None


def test_verified_student_skips_repeated_member_lookup():
    paths = []

    def send(request):
        paths.append(request.url.path)
        if request.url.path == "/educenter/member/getMemberInfo":
            return httpx.Response(
                200,
                json={"success": True, "code": 20000, "data": {"userInfo": {"id": "88"}}},
            )
        return httpx.Response(
            200,
            json={
                "success": True,
                "code": 20000,
                "data": {"items": [{"id": "456", "courseId": "123", "chapterId": "25", "duration": 18.25}]},
            },
        )

    with httpx.Client(base_url=DEFAULT_BASE_URL, transport=httpx.MockTransport(send)) as client:
        source = CourseSource(client, "owner-token", student_id="88")
        source.materials_for("88", "123")
        with pytest.raises(UnauthorizedException, match="不一致"):
            source.materials_for("99", "123")
    assert paths.count("/educenter/member/getMemberInfo") == 0
    assert paths.count("/eduvod/video/getFrontVideoList/123/1/15") == 1
