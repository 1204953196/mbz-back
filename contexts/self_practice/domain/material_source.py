"""出题前的课程素材读取契约。"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CourseMaterial:
    """保留外部来源标识、浮点时长和两种出题文本。"""

    video_id: str
    chapter_id: str
    title: str
    duration_seconds: float
    course_document: str
    summary: str


class MaterialReader(Protocol):
    def materials_for(self, student_id: str, course_id: str) -> list[CourseMaterial]:
        """读指定会话有权访问的课程素材。"""
        ...
