"""课程平台只读适配器，使用调用方已有的会话。"""

from collections import OrderedDict
from collections.abc import Iterator
from threading import Lock
from time import monotonic

import httpx

from contexts.self_practice.domain.material_source import CourseMaterial
from shared.common.exception.base import BadRequestException, InternalErrorException, UnauthorizedException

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


class CourseSource:
    """复用传入的 token。查询失败由调用方处理，适配器不会重新登录。"""

    def __init__(self, client: httpx.Client, token: str, cache: MaterialCache | None = None) -> None:
        if not token.strip():
            raise UnauthorizedException("课程平台登录状态无效")
        self.client = client
        self.token = token
        self.cache = cache

    def materials_for(self, student_id: str, course_id: str) -> list[CourseMaterial]:
        """先校验平台账号与练习学生一致，再读取课程文本。"""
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
            if (
                not isinstance(payload, dict)
                or payload.get("success") is not True
                or payload.get("code") != 20000
            ):
                raise UnauthorizedException("课程平台登录已失效")
            actual = _external_id(payload["data"]["userInfo"]["id"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise UnauthorizedException("无法核实课程平台账号") from None
        if actual != student_id:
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

    def materials(self, course_id: str, *, page_size: int = 15) -> list[CourseMaterial]:
        """读取课程全部素材，只提取与练习和考试有关的文本及元数据。"""
        if not course_id.isascii() or not course_id.isdecimal():
            raise BadRequestException("课程 ID 格式无效")
        path = f"/eduvod/video/getFrontVideoList/{course_id}/{{page}}/{{size}}"
        materials = []
        for record in self._pages(path, page_size):
            try:
                if _external_id(record["courseId"]) != course_id:
                    raise ValueError("mismatched source course")
                materials.append(
                    CourseMaterial(
                        video_id=_external_id(record["id"]),
                        chapter_id=_external_id(record["chapterId"]),
                        title=_text(record.get("title")),
                        duration_seconds=float(record["duration"]),
                        course_document=_text(record.get("courseDocument")),
                        summary=_text(record.get("summary")),
                    )
                )
            except (TypeError, ValueError, KeyError):
                raise InternalErrorException("课程平台返回了无效的素材字段") from None
        return materials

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
                if response.status_code == 401:
                    raise UnauthorizedException("课程平台登录已失效")
                response.raise_for_status()
                payload = response.json()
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
