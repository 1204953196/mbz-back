"""课程系统端口契约（02 文档 §5.3，D1 由组长按 V1.0 冻结）。

依据 D-13：本地桩与真实 HTTP 两个实现共用同一端口，由配置切换。
外部接口 JSON 形状见 02 文档 §6.1。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class CourseApiPort(Protocol):
    """课程系统访问端口。"""

    def get_all_subject(self) -> list[dict]:
        """一级分类树，形如 [{"subjectId": "s1", "subjectName": "人工智能", "children": [...]}]。"""
        ...

    def get_front_course_list(self, subject_id: str, sub_subject_id: str) -> list[dict]:
        """课程列表，含 courseId/courseName/durationMinutes/coverUrl/intro。"""
        ...
