"""出题与批改端口契约（02 文档 §5.1 / §5.2，D1 由组长按 V1.0 冻结）。

本模块是**消费者驱动契约**的唯一定义处：
- self_practice 消费出题/批改能力，端口定义在此
- exam_paper_generation / exam_grading 负责实现端口，**不得**反向依赖 self_practice 的其他模块

契约变更必须走组长流程（02 文档升版本号 + 同步实现方）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from pydantic import BaseModel

# 题型枚举（02 文档 §3.1，权威口径 multi_choice/short_answer/code_fill/scenario）
QUESTION_TYPE_MULTI_CHOICE = "multi_choice"
QUESTION_TYPE_SHORT_ANSWER = "short_answer"
QUESTION_TYPE_CODE_FILL = "code_fill"
QUESTION_TYPE_SCENARIO = "scenario"


class Question(BaseModel):
    """出题产物：跨端口传输的统一题目结构。"""

    question_type: str
    """multi_choice | short_answer | code_fill | scenario"""

    video_id: str | None = None
    stem: str
    options: list[dict]
    """multi_choice: [{"label": "A", "text": "..."}]"""

    code: str | None = None
    """code_fill: 含 ___(1)___ 挖空的代码片段"""

    blanks: list[str]
    """code_fill: 按序答案 ["len(arr)", "-1"]"""

    scenario: str | None = None
    reference_answer: dict
    """multi_choice: {"indexes": [0, 2]} / code_fill: {"values": [...]} / 其余: {"points": [...]}"""

    explanation: str = ""
    review_degraded: bool = False


class QuestionPlan(BaseModel):
    """题量计划：由 self_practice 依据内容长度确定性计算（FR-014/FR-015）。"""

    multi_choice: int = 0
    short_answer: int = 0
    code_fill: int = 0
    scenario: int = 0


class GradeResult(BaseModel):
    """批改产物：单题判分结果（D-11 单题异常隔离）。"""

    question_id: str
    is_correct: bool
    score: float
    """0 / 0.5 / 1"""

    feedback: str = ""
    reference: str = ""
    error_code: str | None = None
    """降级时填 50003（GRADING_DEGRADED）"""


class QuestionGenerationPort(Protocol):
    """出题端口。"""

    def plan_counts(self, content_length: int) -> QuestionPlan:
        """按内容长度确定性映射题量（FR-014/FR-015）。"""
        ...

    def generate(self, content: str, plan: QuestionPlan, videos: Sequence[dict]) -> list[Question]:
        """按 plan 生成题目；LLM 非 JSON 输出重试 1 次后丢弃该题。"""
        ...

    def generate_chapter_exam(self, videos: Sequence[dict]) -> list[Question]:
        """章节考试：融合各视频 title+summary，固定 20/5/1/1（FR-037）。"""
        ...


class GradingPort(Protocol):
    """批改端口。"""

    def grade(self, questions: list[dict], answers: list[dict]) -> list[GradeResult]:
        """不定项选择/代码填空确定性判分；论述/场景调 LLM；单题异常隔离（D-11）。"""
        ...


class TaskLeaseLost(RuntimeError):
    """后台任务租约已被其他工作进程接管，当前进程不得再写入。"""
