"""课程系统适配器。只缓存分类树，课程列表按本轮两个分类 ID 实时查询。"""

import json
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from pydantic.alias_generators import to_camel
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from contexts.sales_assistant.domain.course_details import (
    course_relevance,
    course_title_matches,
    course_title_term,
)
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.domain.recommendation import has_safe_course_name, sanitize_course_intro
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.session import get_session_factory

_COURSE_ERROR = "课程服务暂时不可用，请稍后重试。"
_TREE_TTL = 300
_DATA = Path(__file__).resolve().parents[3] / "data"


@lru_cache(maxsize=1)
def _reviewed_intros() -> dict[tuple[str, str, str], str]:
    """仅在课程与审核时的快照一致时使用精简版，保留课程系统后续更新。"""
    catalog = json.loads((_DATA / "sales_courses.json").read_text(encoding="utf-8"))
    summaries = json.loads((_DATA / "sales_faq" / "course_intros.json").read_text(encoding="utf-8"))
    return {
        (row["id"], row["name"], row["intro"]): summaries[row["name"]]
        for row in catalog if row["name"] in summaries
    }


def _consultation_intro(course_id: str, name: str, intro: str | None) -> str | None:
    if not intro:
        return intro
    summary = _reviewed_intros().get((course_id, name, intro)) or sanitize_course_intro(intro)
    if not summary or len(summary) <= 110:
        return summary
    end = summary.rfind("。", 0, 110)
    return summary[:end + 1] if end >= 20 else summary[:106].rstrip() + "…"


def read_course_intro(session: Session, course_id: str, name: str) -> str | None:
    """只读取与本轮目录匹配的 MySQL 原文；课程卡仍只显示短简介。"""
    try:
        row = session.get(Course, course_id)
        return row.intro if row and row.name == name else None
    except SQLAlchemyError as error:
        raise InternalErrorException(_COURSE_ERROR) from error


def title_groups(engine: Engine, target: str) -> set[tuple[str, str]]:
    """只取候选课名及所属分类，未命中时在进入普通问答前归还连接。"""
    term = course_title_term(target)
    if term == "golang":
        term = "go"
    # MySQL LOCATE 在当前排序规则下会区分中英文冒号和括号。
    # 只用不含标点的片段缩小范围，最终仍按完整的规范化课名判定。
    fragment = max(re.findall(r"[a-z0-9\u4e00-\u9fff]+", term), key=len, default="")
    query = select(Course.name, Course.subject_id, Course.sub_subject_id).where(
        func.locate(fragment, func.replace(Course.name, " ", "")) > 0,
    )
    try:
        with engine.connect() as connection:
            return {
                (primary, child) for name, primary, child in connection.execute(query)
                if primary and child and course_title_matches(target, name, bare=True)
            }
    except SQLAlchemyError as error:
        raise InternalErrorException(_COURSE_ERROR) from error


def match_courses(session: Session, goal: str, hits: list[dict]) -> list[tuple[str, str, str]]:
    """用当前库内的课程名称和简介核实候选，忽略失效 ID；同一门课只取最高分。"""
    scores = {}
    for hit in hits:
        key = hit["metadata"].get("courseId")
        scores[key] = max(scores.get(key, 0.0), hit["score"])
    ranked = []
    try:
        for row in session.scalars(select(Course)):
            if not row.subject_id or not row.sub_subject_id or not has_safe_course_name(row.name):
                continue
            intro = sanitize_course_intro(row.intro) or ""
            short = _consultation_intro(row.id, row.name, row.intro) or ""
            score = course_relevance(goal, f"{row.name}。{short}。{intro}", scores.get(row.id, 0.0))
            if score > 0:
                ranked.append((score, row.subject_id, row.sub_subject_id, row.id))
    except SQLAlchemyError as error:
        raise InternalErrorException(_COURSE_ERROR) from error
    return [(primary, child, key) for _, primary, child, key in sorted(ranked, reverse=True)]


class _Payload(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, strict=True)


class _Child(_Payload):
    sub_subject_id: str
    sub_subject_name: str


class _Subject(_Payload):
    subject_id: str
    subject_name: str
    children: list[_Child]


class _Course(_Payload):
    course_id: str
    course_name: str
    duration_minutes: int | None = None
    cover_url: str | None = None
    intro: str | None = None


_TREE = TypeAdapter(list[_Subject])
_COURSES = TypeAdapter(list[_Course])


class _SubjectCache:
    def __init__(self, cache_ttl: float, clock: Callable[[], float]) -> None:
        self._ttl = cache_ttl
        self._clock = clock
        self._expires = 0.0
        self._tree: list[dict] | None = None
        self._lock = Lock()

    def _load_subjects(self) -> list[dict]:
        raise NotImplementedError

    def get_all_subject(self) -> list[dict]:
        with self._lock:
            if not self._tree or self._clock() >= self._expires:
                self._tree = self._load_subjects()
                self._expires = self._clock() + self._ttl
            return deepcopy(self._tree)


class LocalCourseApiAdapter(_SubjectCache):
    """按会话工厂读取团队 courses 表，每次查询独立关闭会话。"""

    def __init__(
        self, sessions: Callable[[], Session], *, cache_ttl: float = _TREE_TTL,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        super().__init__(cache_ttl, clock)
        self._sessions = sessions

    def _load_subjects(self) -> list[dict]:
        query = select(
            Course.subject_id, func.max(Course.subject_name),
            Course.sub_subject_id, func.max(Course.sub_subject_name),
        ).group_by(Course.subject_id, Course.sub_subject_id)
        query = query.order_by(Course.subject_id, Course.sub_subject_id)
        tree: dict[str, dict] = {}
        try:
            with self._sessions() as session:
                for primary, name, secondary, child_name in session.execute(query):
                    if primary:
                        node = tree.setdefault(primary, {
                            "subjectId": primary, "subjectName": f"未列名分类 {primary}", "children": [],
                        })
                        if name:
                            node["subjectName"] = name
                        if secondary:
                            node["children"].append({
                                "subSubjectId": secondary,
                                "subSubjectName": child_name or f"未列名方向 {secondary}",
                            })
        except SQLAlchemyError as error:
            raise InternalErrorException(_COURSE_ERROR) from error
        # courses 表无法表示暂无在售课的方向。只在本地模式下，用学院 getAllSubject
        # 的快照补齐同名同 ID 分类中缺失的节点，保留数据库里的新方向和旧课归属。
        for saved in _TREE.validate_json((_DATA / "sales_subjects.json").read_bytes()):
            node = tree.get(saved.subject_id)
            if node and node["subjectName"] == saved.subject_name:
                known = {child["subSubjectId"] for child in node["children"]}
                node["children"].extend(
                    child.model_dump(by_alias=True) for child in saved.children
                    if child.sub_subject_id not in known
                )
        return list(tree.values())

    def get_front_course_list(self, subject_id: str, sub_subject_id: str) -> list[dict]:
        query = select(Course).where(Course.subject_id == subject_id, Course.sub_subject_id == sub_subject_id)
        try:
            with self._sessions() as session:
                return [
                    {"courseId": row.id, "courseName": row.name,
                     "durationMinutes": row.duration_minutes or None,
                     "coverUrl": row.cover_url, "intro": _consultation_intro(row.id, row.name, row.intro)}
                    for row in session.scalars(query.order_by(Course.id))
                ]
        except SQLAlchemyError as error:
            raise InternalErrorException(_COURSE_ERROR) from error


class HttpCourseApiAdapter(_SubjectCache):
    """将 02 §6.1 的 HTTP 响应映射成冻结端口的数据形状。"""

    def __init__(
        self, client: httpx.Client, *, cache_ttl: float = _TREE_TTL, clock: Callable[[], float] = monotonic,
    ) -> None:
        super().__init__(cache_ttl, clock)
        self._client = client

    def _get(self, path: str, schema: TypeAdapter, params: dict[str, str] | None = None) -> list[dict]:
        try:
            response = self._client.get(path, params=params)
            response.raise_for_status()
            records = schema.validate_json(response.content)
            return [item.model_dump(by_alias=True) for item in records]
        except (httpx.HTTPError, ValidationError) as error:
            raise InternalErrorException(_COURSE_ERROR) from error

    def _load_subjects(self) -> list[dict]:
        return self._get("getAllSubject", _TREE)

    def get_front_course_list(self, subject_id: str, sub_subject_id: str) -> list[dict]:
        params = {"subjectId": subject_id, "subSubjectId": sub_subject_id}
        courses = self._get("getFrontCourseList", _COURSES, params)
        for course in courses:
            course["intro"] = _consultation_intro(course["courseId"], course["courseName"], course["intro"])
        return courses


@contextmanager
def open_course_api(
    mode: Literal["local", "http"] = "local", *, database_url: str | None = None,
    base_url: str | None = None, transport: httpx.BaseTransport | None = None,
) -> Iterator[CourseApiPort]:
    """供组合入口注入配置，在应用生命周期内复用分类缓存与 HTTP 客户端。"""
    if mode == "local":
        yield LocalCourseApiAdapter(get_session_factory(database_url))
        return
    url = httpx.URL(base_url or "")
    if mode != "http" or not url.host or url.scheme not in {"http", "https"}:
        raise ValueError("HTTP 课程模式需要有效的课程服务地址")
    with httpx.Client(base_url=url, timeout=5.0, transport=transport) as client:
        yield HttpCourseApiAdapter(client)
