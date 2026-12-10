"""从已匹配的课程生成只介绍名称和核心内容的推荐话术。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .constants import MATCHING_COURSES_REPLY, NO_MATCHING_COURSES_REPLY, RECOMMENDATION_RED_LINES

_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？；!?;])|\r?\n")


@dataclass(frozen=True)
class CourseSummary:
    """推荐话术可使用的课程内容。"""

    name: str
    intro: str = ""


def build_recommendation_reply(courses: Sequence[CourseSummary]) -> str:
    """使用课程源中的名称和简介生成确定性回复。"""
    if not courses:
        return NO_MATCHING_COURSES_REPLY

    summaries: list[str] = []
    for course in courses:
        name = course.name.strip()
        if not name or RECOMMENDATION_RED_LINES.search(name):
            continue
        content = "".join(
            sentence.strip()
            for sentence in _SENTENCE_BOUNDARY.split(course.intro)
            if not RECOMMENDATION_RED_LINES.search(sentence)
        ).rstrip("。！？；!?;")
        summaries.append(f"《{name}》{content}。")

    return "".join(summaries) or MATCHING_COURSES_REPLY
