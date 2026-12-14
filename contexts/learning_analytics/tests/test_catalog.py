"""课程目录适配器测试：全部使用 MockTransport，不访问真实网络。"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from contexts.learning_analytics.domain.models import CatalogCourse
from contexts.learning_analytics.infrastructure.catalog import (
    CourseCatalogClient,
    TokenIdentityCache,
)
from shared.common.exception.base import InternalErrorException, UnauthorizedException

BASE_URL = "https://www.mbz-edu.cn"

#: 上游真实的雪花 ID，超出 JS 安全整数范围，必须按字符串处理。
COURSE_ID = "1947866074820304898"
CHAPTER_A = "1949536597392482305"
CHAPTER_B = "1952839758392482306"
VIDEO_A = "2038618714734256130"


def envelope(items: list[dict], *, page: int = 1, has_next: bool = False) -> dict:
    return {
        "success": True,
        "code": 20000,
        "message": "成功",
        "data": {"current": page, "items": items, "hasNext": has_next},
    }


def member(user_id: object) -> dict:
    """上游鉴权响应；user_id 为 None 时模拟 token 过期（成功码但无身份）。"""
    return {
        "success": True,
        "code": 20000,
        "message": "成功",
        "data": {"userInfo": None if user_id is None else {"id": user_id}},
    }


def build(handler: Any, token: str = "token-ok") -> CourseCatalogClient:
    client = httpx.Client(
        base_url=BASE_URL,
        transport=httpx.MockTransport(handler),
    )
    return CourseCatalogClient(client, token, TokenIdentityCache())


def video_rows() -> list[dict[str, Any]]:
    """三个课件、两个章节；上游用整数返回雪花 ID，适配器必须转成字符串。"""

    def row(offset: int, chapter: str, title: str) -> dict[str, Any]:
        return {
            "id": int(VIDEO_A) + offset,
            "courseId": int(COURSE_ID),
            "chapterId": int(chapter),
            "title": title,
        }

    return [
        row(0, CHAPTER_A, "注意力机制"),
        row(1, CHAPTER_A, "多头注意"),
        row(2, CHAPTER_B, "位置编码"),
    ]


def test_load_reads_courses_and_numbers_chapters() -> None:
    """验证课程标题、课件数量与章节编号都来自真实接口响应。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in path:
            assert path.endswith("/1/8")
            # 已购课程接口缺 body 会直接 500，必须带空 JSON 对象。
            assert request.headers.get("content-type") == "application/json"
            assert request.content == b"{}"
            row = {
                "courseId": int(COURSE_ID),
                "course": {"id": int(COURSE_ID), "title": "Transformer 实战"},
            }
            return httpx.Response(200, json=envelope([row]))
        assert "/getFrontVideoList/" in path
        return httpx.Response(200, json=envelope(video_rows()))

    catalog = build(handler).load(COURSE_ID)

    assert [course.course_id for course in catalog.courses] == [COURSE_ID]
    assert catalog.courses[0].title == "Transformer 实战"
    assert [video.video_id for video in catalog.videos] == [
        VIDEO_A,
        "2038618714734256131",
        "2038618714734256132",
    ]
    # 上游只给 chapterId，章节名按首次出现顺序推导，同一章节必须同名。
    assert [video.chapter_title for video in catalog.videos] == [
        "第1章",
        "第1章",
        "第2章",
    ]


def test_load_prefers_upstream_chapter_title() -> None:
    """上游若返回章节名，必须优先使用，不能用「第 N 章」覆盖。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in path:
            return httpx.Response(200, json=envelope([{"courseId": COURSE_ID, "title": "课程"}]))
        return httpx.Response(
            200,
            json=envelope(
                [
                    {
                        "id": VIDEO_A,
                        "courseId": COURSE_ID,
                        "chapterId": CHAPTER_A,
                        "chapterTitle": "  注意力  机制 ",
                    }
                ]
            ),
        )

    catalog = build(handler).load(COURSE_ID)

    assert catalog.videos[0].chapter_title == "注意力 机制"


def test_load_follows_pagination() -> None:
    """有下一页时必须继续读，最后一页结束后不能再发请求。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in request.url.path:
            page = 1 if request.url.path.endswith("/1/8") else 2
            items = [{"courseId": f"900{page}", "title": f"课程{page}"}]
            return httpx.Response(200, json=envelope(items, page=page, has_next=page == 1))
        return httpx.Response(200, json=envelope([]))

    catalog = build(handler).load(COURSE_ID)

    assert [course.course_id for course in catalog.courses] == ["9001", "9002"]
    assert catalog.videos == ()
    # 1 次鉴权 + 2 页课程 + 每门课 1 次空素材页；分页不能多读一页。
    assert len(calls) == 5
    assert calls.count("/eduservice/coursefront/getUsersCourseList/1/8") == 1


def test_expired_session_returns_unauthorized() -> None:
    """token 过期时上游仍回 20000，但 userInfo 为 null，必须判为未授权。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=member(None))

    with pytest.raises(UnauthorizedException):
        build(handler).load(COURSE_ID)


def test_other_student_token_is_rejected() -> None:
    """课程会话与请求的学生不一致时不允许读他人课程。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=member(COURSE_ID))

    with pytest.raises(UnauthorizedException):
        build(handler).load("1234567890")


def test_upstream_failure_is_not_reported_as_logout() -> None:
    """上游 5xx 属于可用性问题，不能提示用户重新登录。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        return httpx.Response(502, text="bad gateway")

    with pytest.raises(InternalErrorException):
        build(handler).load(COURSE_ID)


def test_invalid_payload_is_rejected() -> None:
    """形状不对的响应不能静默当成空目录。

    静默返回空目录会让页面显示“0 门课”，把上游故障伪装成真实数据。
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        return httpx.Response(200, json={"success": True, "code": 20000, "data": {}})

    with pytest.raises(InternalErrorException):
        build(handler).load(COURSE_ID)


def test_blank_token_is_rejected_before_any_request() -> None:
    """空 token 不发起任何请求，直接按未授权处理。"""

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("不应发起请求")

    with pytest.raises(UnauthorizedException):
        build(handler, token="   ")


def test_identity_cache_skips_repeated_member_lookup() -> None:
    """同一 token 连续两次读数只调用一次鉴权接口。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        return httpx.Response(200, json=envelope([]))

    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handler))
    cache = TokenIdentityCache()
    catalog = CourseCatalogClient(client, "token-ok", cache)

    catalog.load(COURSE_ID)
    catalog.load(COURSE_ID)

    assert calls.count("/educenter/member/getMemberInfo") == 1


def test_invalid_course_rows_are_skipped() -> None:
    """缺 ID 或标题类型不对的课程行不能污染目录。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in path:
            return httpx.Response(
                200,
                json=envelope(
                    [
                        {"courseId": 1.5, "title": "浮点 ID 不合法"},
                        {"courseId": COURSE_ID, "title": 123},
                        {"courseId": COURSE_ID, "title": "重复课程"},
                    ]
                ),
            )
        return httpx.Response(200, json=envelope([]))

    catalog = build(handler).load(COURSE_ID)

    assert [course.course_id for course in catalog.courses] == [COURSE_ID]
    # 标题类型不对时退回课程 ID，课程本身仍然有效。
    assert catalog.courses[0].title == COURSE_ID


def test_video_without_chapter_keeps_null_chapter() -> None:
    """课件缺章节时保留 None，由统计层决定该题是否进入趋势。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in path:
            return httpx.Response(200, json=envelope([{"courseId": COURSE_ID, "title": "课程"}]))
        return httpx.Response(
            200,
            json=envelope([{"id": VIDEO_A, "courseId": COURSE_ID, "chapterId": None}]),
        )

    catalog = build(handler).load(COURSE_ID)

    assert catalog.videos[0].chapter_id is None
    assert catalog.videos[0].chapter_title is None


def test_mismatched_course_video_is_rejected() -> None:
    """素材接口返回别的课程时不能当成当前课程课件。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        if "/getUsersCourseList/" in path:
            return httpx.Response(200, json=envelope([{"courseId": COURSE_ID, "title": "课程"}]))
        return httpx.Response(
            200,
            json=envelope([{"id": VIDEO_A, "courseId": "999", "chapterId": CHAPTER_A}]),
        )

    with pytest.raises(InternalErrorException):
        build(handler).load(COURSE_ID)


def test_non_numeric_course_id_never_reaches_upstream() -> None:
    """非数字课程 ID 不发请求，避免把非法路径打给上游。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/getMemberInfo"):
            return httpx.Response(200, json=member(COURSE_ID))
        return httpx.Response(200, json=envelope([{"courseId": "course-x", "title": "外部课程"}]))

    catalog = build(handler).load(COURSE_ID)

    assert catalog.courses == (CatalogCourse("course-x", "外部课程"),)
    assert catalog.videos == ()
    assert all("getFrontVideoList" not in call for call in calls)
