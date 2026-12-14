"""从已匹配的课程生成只介绍名称和核心内容的推荐话术。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .constants import MATCHING_COURSES_REPLY, NO_MATCHING_COURSES_REPLY, RECOMMENDATION_RED_LINES
from .reply_text import answer_body

_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？；!?;\n])|(?<=\.)(?=\s|[\u3400-\u9fff]|$)")


@dataclass(frozen=True)
class CourseSummary:
    """推荐话术可使用的课程内容。"""

    name: str
    intro: str = ""


def has_safe_course_name(name: str) -> bool:
    return bool(name.strip()) and not RECOMMENDATION_RED_LINES.search(name)


def sanitize_course_intro(intro: str | None) -> str | None:
    """保留可展示的课程内容，过滤包含话术红线的整句。"""
    if not intro:
        return intro
    return "".join(
        sentence for sentence in _SENTENCE_BOUNDARY.split(answer_body(intro))
        if not RECOMMENDATION_RED_LINES.search(sentence)
        and not re.search(r"保证你|保证扎实|确保学会|带你平稳过[度渡]试用期|保过|保证月薪", sentence)
    ).strip() or None


def build_recommendation_reply(courses: Sequence[CourseSummary]) -> str:
    """使用课程源中的名称和简介生成确定性回复。"""
    if not courses:
        return NO_MATCHING_COURSES_REPLY

    summaries: list[str] = []
    for course in courses:
        name = course.name.strip()
        if not has_safe_course_name(name):
            continue
        content = (sanitize_course_intro(course.intro) or "").rstrip("。！？；!?;.")
        summaries.append(f"《{name}》{content}。")

    return "".join(summaries) or MATCHING_COURSES_REPLY
