"""课程平台课程目录只读适配器。

学情看板的「已购课程数」和「课件总数」必须是课程平台上的真实数据。本地
`student_courses` / `videos` / `chapters` 三张缓存表在真实部署里没有任何写入方，
读它们只会得到 0 门课。因此这里用调用方传入的课程平台 token 直接读取上游
只读接口，与练习模块各持一份实现，避免 context 之间互相 import。

适配器只做 GET/POST 读取，不写任何表，也不缓存业务数据；仅对 token 到学员
身份的映射做 60 秒短期缓存，避免同一会话反复调用鉴权接口。
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator
from hashlib import sha256
from threading import Lock
from time import monotonic

import httpx

from contexts.learning_analytics.domain.models import (
    CatalogCourse,
    CatalogVideo,
    CourseCatalog,
)
from contexts.learning_analytics.domain.ports import CourseCatalogPort
from shared.common.exception.base import InternalErrorException, UnauthorizedException

#: 课程平台固定域名，与练习模块保持同一上游。
DEFAULT_BASE_URL = "https://www.mbz-edu.cn"

#: 单次上游请求超时。学情是整页接口，宁可降级到本地缓存也不要拖住页面。
REQUEST_TIMEOUT_SECONDS = 5.0

#: 整份目录的总预算（课程列表翻页 + 每门课课件翻页共用）。超预算就返回
#: 已拿到的部分，避免把一次学情请求拖到几十秒。
#: 正常账号 1~2 秒即可完成，这里只是极端情况（课程极多或上游变慢）的兜底，
#: 必须远小于看板请求本身的超时，才能保证降级发生在页面断开之前。
CATALOG_BUDGET_SECONDS = 12.0

#: 上游已购课程与课件列表接口，分页参数直接拼在路径里。
COURSES_PATH = "/eduservice/coursefront/getUsersCourseList/{page}/{size}"
VIDEOS_PATH = "/eduvod/video/getFrontVideoList/{course_id}/{page}/{size}"

#: 上游表示「登录凭证无效」的业务码：40100 为鉴权失败，20081 为凭证过期。
EXPIRED_CODES = (40100, 20081)

#: 上游章节 id 在视频记录里可能使用的字段名。
CHAPTER_ID_KEYS = ("chapterId", "chapter_id")
#: 上游若返回章节名，优先使用；目前联调到的响应只有 chapterId。
CHAPTER_TITLE_KEYS = ("chapterTitle", "chapterName", "chapterTitleName")


def _external_id(value: object) -> str:
    """上游雪花 ID 允许整数和字符串，拒绝已经转成浮点的值。

    雪花 ID 超出 JS 安全整数范围，一旦被当作 float 解析就会静默丢精度，
    表现为"查到了但 ID 对不上"。
    """
    if type(value) not in (int, str) or not str(value).strip():
        raise ValueError("invalid source id")
    return str(value)


def _text(value: object) -> str:
    """可空文本字段统一为空字符串；其他类型视为非法响应。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid source text")
    return value


class TokenIdentityCache:
    """短期缓存 token 对应的学员 ID，避免每次请求都调用鉴权接口。"""

    def __init__(self, ttl_seconds: float = 60, capacity: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.capacity = capacity
        self._lock = Lock()
        self._rows: OrderedDict[str, tuple[float, str]] = OrderedDict()

    @staticmethod
    def _key(token: str) -> str:
        # 内存里只保留 token 摘要，不出现原始会话。
        return sha256(token.encode()).hexdigest()

    def get(self, token: str) -> str | None:
        key = self._key(token)
        with self._lock:
            entry = self._rows.get(key)
            if entry is None:
                return None
            expires_at, student_id = entry
            if monotonic() >= expires_at:
                del self._rows[key]
                return None
            self._rows.move_to_end(key)
            return student_id

    def put(self, token: str, student_id: str) -> None:
        key = self._key(token)
        with self._lock:
            self._rows[key] = (monotonic() + self.ttl_seconds, student_id)
            self._rows.move_to_end(key)
            while len(self._rows) > self.capacity:
                self._rows.popitem(last=False)


class CourseCatalogClient(CourseCatalogPort):
    """用调用方已有的课程平台会话读取真实课程目录。

    鉴权失败抛 `UnauthorizedException`（接口层换成 401，提示重新登录）；
    接口不可用或响应形状异常抛 `InternalErrorException`，由事件源降级到
    本地缓存，保证学情页不整体报错。
    """

    def __init__(
        self,
        client: httpx.Client,
        token: str,
        identity_cache: TokenIdentityCache | None = None,
    ) -> None:
        if not token.strip():
            raise UnauthorizedException("课程平台登录状态已失效")
        self.client = client
        self.token = token
        self.identity_cache = identity_cache

    def load(self, student_id: str) -> CourseCatalog:
        """读取已购课程与课件，并按首次出现顺序给章节编号。

        课程列表翻页与每门课的课件翻页共享同一个截止时间：上游变慢或课程
        极多时，任何一步超出预算都立刻停止，返回已读到的部分。宁可少算几门
        课的课件，也不能让看板请求落到前端超时之后（那样是整页报错，
        比少算数据严重得多）。
        """
        self._ensure_owner(student_id)
        deadline = monotonic() + CATALOG_BUDGET_SECONDS
        courses: list[CatalogCourse] = []
        seen_courses: set[str] = set()
        for row in self._pages(COURSES_PATH, 8, with_body=True, deadline=deadline):
            course = self._course(row)
            if course is None or course.course_id in seen_courses:
                continue
            seen_courses.add(course.course_id)
            courses.append(course)

        videos: list[CatalogVideo] = []
        for course in courses:
            if monotonic() > deadline:
                # 课程过多时保留已读到的部分，宁可少算课件也不让页面超时。
                break
            videos.extend(self._videos(course.course_id, deadline))
        return CourseCatalog(courses=tuple(courses), videos=tuple(videos))

    def member_id(self) -> str:
        """校验会话并返回真实学员 ID。"""
        try:
            response = self.client.get(
                "/educenter/member/getMemberInfo",
                headers={"token": self.token},
                follow_redirects=False,
            )
            if response.status_code in (401, 403):
                raise UnauthorizedException("课程平台登录已失效")
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict) and payload.get("code") in EXPIRED_CODES:
                raise UnauthorizedException("课程平台登录已失效")
            if (
                not isinstance(payload, dict)
                or payload.get("success") is not True
                or payload.get("code") != 20000
            ):
                raise ValueError("invalid member response")
            user = payload["data"]["userInfo"]
            if not isinstance(user, dict):
                # token 过期时上游仍返回 code=20000 + message="成功"，
                # 只是 userInfo 为 null，必须单独判定。
                raise UnauthorizedException("课程平台登录状态已失效，请重新登录")
            return _external_id(user["id"])
        except UnauthorizedException:
            raise
        except httpx.HTTPStatusError as error:
            # 上游 5xx/限流不是登录失效，不能误导用户重新登录。
            raise InternalErrorException("课程平台暂时不可用，请稍后重试") from error
        except httpx.HTTPError as error:
            raise InternalErrorException("无法连接课程平台，请稍后重试") from error
        except (ValueError, TypeError, KeyError):
            raise InternalErrorException("课程平台返回了无效的账号信息") from None

    def _ensure_owner(self, student_id: str) -> None:
        """确认课程会话的主人与请求的学生一致，避免串号读取他人课程。"""
        owner = None
        if self.identity_cache is not None:
            owner = self.identity_cache.get(self.token)
        if owner is None:
            owner = self.member_id()
            if self.identity_cache is not None:
                self.identity_cache.put(self.token, owner)
        if owner != student_id:
            raise UnauthorizedException("课程平台账号与当前学生不一致")

    @staticmethod
    def _course(row: dict) -> CatalogCourse | None:
        """从已购课程记录中取出课程 ID 与标题。

        上游把课程对象放在 `course` / `courseInfo` / `courseVo` / `courseModel`
        之一，历史响应还出现过直接平铺的形式，这里都兼容。
        """
        nested = (
            row.get("course")
            or row.get("courseInfo")
            or row.get("courseVo")
            or row.get("courseModel")
        )
        course = nested if isinstance(nested, dict) else row
        external_id = row.get("courseId") or course.get("id") or row.get("id")
        try:
            course_id = _external_id(external_id)
        except ValueError:
            return None
        title = ""
        try:
            title = _text(course.get("title") or row.get("courseTitle")).strip()
        except ValueError:
            title = ""
        return CatalogCourse(course_id=course_id, title=title or course_id)

    def _videos(self, course_id: str, deadline: float | None = None) -> list[CatalogVideo]:
        """读取一门课的课件，并按章节首次出现顺序编号。

        上游只返回 `chapterId`，没有章节名。用「第 N 章」作为展示名，与练习页
        的章节选择器保持一致；若将来上游补上章节名，会自动优先使用。
        """
        if not course_id.isascii() or not course_id.isdecimal():
            # 课程 ID 是雪花数字；非法 ID 不请求上游，直接跳过。
            return []
        path = VIDEOS_PATH.format(course_id=course_id, page="{page}", size="{size}")
        order: list[str] = []
        explicit: dict[str, str] = {}
        rows: list[dict] = []
        for record in self._pages(path, 15, deadline=deadline):
            try:
                if _external_id(record.get("courseId")) != course_id:
                    raise ValueError("mismatched source course")
                video_id = _external_id(record.get("id"))
            except (ValueError, KeyError):
                raise InternalErrorException("课程平台返回了无效的课件字段") from None
            chapter_id = self._chapter_id(record)
            if chapter_id and chapter_id not in order:
                order.append(chapter_id)
            if chapter_id and chapter_id not in explicit:
                title = self._chapter_title(record)
                if title:
                    explicit[chapter_id] = title
            rows.append(
                {
                    "video_id": video_id,
                    "chapter_id": chapter_id,
                    "title": self._video_title(record),
                }
            )

        index = {chapter_id: position for position, chapter_id in enumerate(order, start=1)}
        result: list[CatalogVideo] = []
        for row in rows:
            chapter_id = row["chapter_id"]
            title = None
            if chapter_id:
                title = explicit.get(chapter_id) or f"第{index[chapter_id]}章"
            result.append(
                CatalogVideo(
                    video_id=row["video_id"],
                    course_id=course_id,
                    chapter_id=chapter_id,
                    chapter_title=title,
                    title=row["title"],
                )
            )
        return result

    @staticmethod
    def _video_title(record: dict) -> str | None:
        """取课件标题作为知识点展示名；缺失或非法时返回 None。"""
        try:
            text = _text(record.get("title") or "").strip()
        except ValueError:
            return None
        return text or None

    @staticmethod
    def _chapter_id(record: dict) -> str | None:
        for key in CHAPTER_ID_KEYS:
            try:
                return _external_id(record.get(key))
            except ValueError:
                continue
        return None

    @staticmethod
    def _chapter_title(record: dict) -> str:
        for key in CHAPTER_TITLE_KEYS:
            value = record.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:40]
        return ""

    def _pages(
        self,
        template: str,
        page_size: int,
        with_body: bool = False,
        deadline: float | None = None,
    ) -> Iterator[dict]:
        """按上游分页协议读取记录，遇到异常形状立即失败。

        已购课程接口要求 `Content-Type: application/json` 加空对象 body，
        缺任意一项上游都会直接 500（实测），所以 `with_body` 必须显式传入；
        课件列表接口反过来不接受 body。

        `deadline` 是整份目录的截止时间：每翻一页前检查一次，超时就直接
        结束迭代并保留已读到的记录。没有这个检查时，课程列表最多能翻 50 页，
        上游一慢就会把请求拖到前端超时之后。

        只做边界校验，不重试、不重新登录：重试会把单次超时叠加成页面卡顿。
        """
        page = 1
        while page <= 50:
            if deadline is not None and monotonic() > deadline:
                return
            url = template.format(page=page, size=page_size)
            try:
                response = self.client.post(
                    url,
                    headers=(
                        {"token": self.token, "Content-Type": "application/json"}
                        if with_body
                        else {"token": self.token}
                    ),
                    content="{}" if with_body else None,
                    follow_redirects=False,
                )
                if response.status_code in (401, 403):
                    raise UnauthorizedException("课程平台登录已失效")
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and payload.get("code") in EXPIRED_CODES:
                    raise UnauthorizedException("课程平台登录状态已失效，请重新登录")
                if (
                    not isinstance(payload, dict)
                    or payload.get("success") is not True
                    or payload.get("code") != 20000
                ):
                    raise ValueError("invalid response")
                data = payload["data"]
                items = data["items"]
                if (
                    data.get("current", page) != page
                    or not isinstance(items, list)
                    or not all(isinstance(item, dict) for item in items)
                ):
                    raise ValueError("invalid page")
                has_next = data.get("hasNext")
                if not isinstance(has_next, bool):
                    pages = data.get("pages")
                    has_next = isinstance(pages, int) and page < pages
                if has_next and not items:
                    raise ValueError("empty non-final page")
            except UnauthorizedException:
                raise
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                raise InternalErrorException("课程平台接口不可用或响应格式无效") from None
            yield from items
            if not has_next:
                return
            page += 1
        raise InternalErrorException("课程平台分页超出预期")

    def __repr__(self) -> str:  # pragma: no cover - 便于日志排查，不含 token
        return f"CourseCatalogClient(base_url={self.client.base_url})"
