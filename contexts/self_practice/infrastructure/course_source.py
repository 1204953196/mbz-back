"""课程平台只读适配器，使用调用方已有的会话。"""

from collections import OrderedDict
from collections.abc import Iterator
from hashlib import sha256
from threading import Lock
from time import monotonic

import httpx

from contexts.self_practice.domain.material_source import CourseMaterial
from shared.common.exception.base import (
    BadRequestException,
    InternalErrorException,
    NotFoundException,
    UnauthorizedException,
)

DEFAULT_BASE_URL = "https://www.mbz-edu.cn"


class MaterialCache:
    """短期保存已读素材。账号先向上游验证，缓存只保存出题字段。"""

    def __init__(self, ttl_seconds: float = 600, capacity: int = 128) -> None:
        self.ttl_seconds = ttl_seconds
        self.capacity = capacity
        self._lock = Lock()
        self._rows: OrderedDict[tuple[str, str], tuple[float, tuple[CourseMaterial, ...]]] = OrderedDict()

    def get(self, key: tuple[str, str]) -> list[CourseMaterial] | None:
        with self._lock:
            entry = self._rows.get(key)
            if entry is None:
                return None
            expires_at, rows = entry
            if monotonic() >= expires_at:
                del self._rows[key]
                return None
            self._rows.move_to_end(key)
            return list(rows)

    def put(self, key: tuple[str, str], rows: list[CourseMaterial]) -> None:
        with self._lock:
            self._rows[key] = (monotonic() + self.ttl_seconds, tuple(rows))
            self._rows.move_to_end(key)
            while len(self._rows) > self.capacity:
                self._rows.popitem(last=False)


def _external_id(value: object) -> str:
    """上游雪花 ID 允许整数和字符串，拒绝已经转换为浮点的值。"""
    if type(value) not in (int, str) or not str(value).strip():
        raise ValueError("invalid source id")
    return str(value)


def _text(value: object) -> str:
    """可空字段统一为空字符串，异常类型不能进入出题前的清洗。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("invalid source text")
    return value


class IdentityCache:
    """短期缓存 token 对应的学员 ID，避免轮询接口反复调用上游鉴权。"""

    def __init__(self, ttl_seconds: float = 60, capacity: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.capacity = capacity
        self._lock = Lock()
        self._rows: OrderedDict[str, tuple[float, str]] = OrderedDict()

    @staticmethod
    def _key(token: str) -> str:
        # 只保留 token 的摘要，内存中不出现原始会话。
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
        with self._lock:
            self._rows[self._key(token)] = (monotonic() + self.ttl_seconds, student_id)
            self._rows.move_to_end(self._key(token))
            while len(self._rows) > self.capacity:
                self._rows.popitem(last=False)


class CourseSource:
    """复用传入的 token。查询失败由调用方处理，适配器不会重新登录。"""

    def __init__(
        self,
        client: httpx.Client,
        token: str,
        cache: MaterialCache | None = None,
        *,
        student_id: str | None = None,
    ) -> None:
        if not token.strip():
            raise UnauthorizedException("课程平台登录状态无效")
        self.client = client
        self.token = token
        self.cache = cache
        # 路由层已完成身份核验或命中短期缓存时，素材读取不再重复调用 memberInfo。
        self.student_id = student_id

    def member_id(self) -> str:
        """向课程平台校验当前会话，返回真实学员 ID。"""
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
            if isinstance(payload, dict) and payload.get("code") == 40100:
                raise UnauthorizedException("课程平台登录已失效")
            if (
                not isinstance(payload, dict)
                or payload.get("success") is not True
                or payload.get("code") != 20000
            ):
                raise ValueError("invalid member response")
            return _external_id(payload["data"]["userInfo"]["id"])
        except UnauthorizedException:
            raise
        except httpx.HTTPStatusError as error:
            # 上游 5xx/限流不是登录失效，不能误导用户重新登录。
            raise InternalErrorException("课程平台暂时不可用，请稍后重试") from error
        except httpx.HTTPError as error:
            raise InternalErrorException("无法连接课程平台，请稍后重试") from error
        except (ValueError, TypeError, KeyError):
            raise InternalErrorException("课程平台返回了无效的账号信息") from None

    def materials_for(self, student_id: str, course_id: str) -> list[CourseMaterial]:
        """先校验平台账号与练习学生一致，再读取课程文本。"""
        if self.student_id is not None:
            if self.student_id != student_id:
                raise UnauthorizedException("课程平台账号与当前学生不一致")
        elif self.member_id() != student_id:
            raise UnauthorizedException("课程平台账号与当前学生不一致")
        key = (student_id, course_id)
        if self.cache is not None:
            cached = self.cache.get(key)
            if cached is not None:
                return cached
        materials = self.materials(course_id)
        if self.cache is not None:
            self.cache.put(key, materials)
        return materials

    def purchased_courses(self, *, page_size: int = 8) -> list[dict]:
        """读取已购课程分页，保留来路字段供正式课程选择器使用。"""
        return list(self._pages("/eduservice/coursefront/getUsersCourseList/{page}/{size}", page_size, {}))

    def course_title(self, student_id: str, course_id: str) -> str:
        """从已购课程列表确认归属并返回课程名；本地缓存缺行时也能校验真实账号。"""
        if self.student_id is not None and self.student_id != student_id:
            raise UnauthorizedException("课程平台账号与当前学生不一致")
        for row in self.purchased_courses():
            nested = (
                row.get("course")
                or row.get("courseInfo")
                or row.get("courseVo")
                or row.get("courseModel")
            )
            course = nested if isinstance(nested, dict) else row
            external_id = row.get("courseId") or course.get("id") or row.get("id")
            try:
                owner_course_id = _external_id(external_id)
            except ValueError:
                continue
            if owner_course_id != course_id:
                continue
            title = _text(course.get("title") or row.get("courseTitle")).strip()
            return title or course_id
        raise NotFoundException("未找到该学生的已购课程")

    def materials(self, course_id: str, *, page_size: int = 15) -> list[CourseMaterial]:
        """读取课程全部素材，只提取与练习和考试有关的文本及元数据。"""
        if not course_id.isascii() or not course_id.isdecimal():
            raise BadRequestException("课程 ID 格式无效")
        path = f"/eduvod/video/getFrontVideoList/{course_id}/{{page}}/{{size}}"
        ordered = []
        for record in self._pages(path, page_size):
            try:
                if _external_id(record["courseId"]) != course_id:
                    raise ValueError("mismatched source course")
                ordered.append((
                    int(record.get("sort") or 0),
                    CourseMaterial(
                        video_id=_external_id(record["id"]),
                        chapter_id=_external_id(record["chapterId"]),
                        title=_text(record.get("title")),
                        duration_seconds=float(record.get("duration") or 0),
                        course_document=_text(record.get("courseDocument")),
                        summary=_text(record.get("summary")),
                    ),
                ))
            except (TypeError, ValueError, KeyError):
                raise InternalErrorException("课程平台返回了无效的素材字段") from None
        # 用课件排序字段和 ID 稳定排序，前后端采用同一个章节区间。
        return [item for _, item in sorted(ordered, key=lambda pair: (pair[0], pair[1].video_id))]

    def _pages(self, template: str, page_size: int, body: dict | None = None) -> Iterator[dict]:
        """沿用接口分页，检查页码和有下一页的空页，避免循环拉取。"""
        if not 1 <= page_size <= 100:
            raise BadRequestException("课程平台分页大小无效")
        for page in range(1, 101):
            try:
                response = self.client.post(
                    template.format(page=page, size=page_size),
                    headers={"token": self.token},
                    json=body,
                    follow_redirects=False,
                )
                if response.status_code in (401, 403):
                    raise UnauthorizedException("课程平台登录已失效")
                response.raise_for_status()
                payload = response.json()
                if isinstance(payload, dict) and payload.get("code") == 40100:
                    raise UnauthorizedException("课程平台登录已失效")
                if not isinstance(payload, dict):
                    raise ValueError("invalid response")
                if payload.get("success") is not True or payload.get("code") != 20000:
                    raise InternalErrorException("课程平台拒绝了查询，请检查登录状态")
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
            except (httpx.HTTPError, ValueError, TypeError, KeyError):
                raise InternalErrorException("课程平台接口不可用或响应格式无效") from None
            yield from items
            if not has_next:
                return
        raise InternalErrorException("课程平台分页超出预期")
