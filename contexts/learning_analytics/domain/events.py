"""学情分析消费的领域事件。

这些事件属于学情模块自己的边界契约，不引用练习、批改或答疑上下文的模型。
上游即使从数据库、消息队列或 HTTP 投递，也必须先转换成这里的事件，再交给
学情消费者。事件只包含统计所需的业务事实，不携带题干、答案正文等敏感内容。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class StudentSeen:
    """学生已进入本域。

    事件源对任何 studentId 都会先投递它（课程平台已登录、本地还没同步也算），
    因此它的存在只表示“有人来查学情”，不表示本地一定有这个学生的档案。
    """

    event_id: str
    student_id: str


@dataclass(frozen=True, slots=True)
class CourseEnrolled:
    """学生已加入一门课程，用于计算已购课程数。"""

    event_id: str
    student_id: str
    course_id: str


@dataclass(frozen=True, slots=True)
class VideoAvailable:
    """已购课程中存在一条视频元数据，用于计算课程范围内的视频总数。"""

    event_id: str
    student_id: str
    course_id: str
    video_id: str


@dataclass(frozen=True, slots=True)
class VideoCompleted:
    """学生完成一条视频，用于计算完成数和最近视频学习时间。"""

    event_id: str
    student_id: str
    video_id: str
    completed_at: datetime


@dataclass(frozen=True, slots=True)
class AnswerGraded:
    """一道作答已经判分。

    事件名明确表示“已判分”，从入口就避免把尚未提交或尚未完成的作答误算进
    正确率。题型、得分和章节信息足以完成统计，不需要携带答案正文。
    """

    event_id: str
    student_id: str
    practice_id: str
    answer_id: str
    question_type: str
    is_correct: bool
    score: float
    answered_at: datetime
    chapter_id: str | None = None
    chapter_title: str | None = None
    question_text: str | None = None
    session_type: str = "practice"
    #: 模块归属：课程平台上一门已购课程就是一个模块。章节信息只用于定位
    #: 具体知识点，趋势图的分组按钮按模块（课程）切换，因此作答事件必须
    #: 自带模块归属，不能事后从目录反查。
    course_id: str | None = None
    course_title: str | None = None


@dataclass(frozen=True, slots=True)
class TutoringAsked:
    """学生向助教发起一次答疑。"""

    event_id: str
    student_id: str
    conversation_id: str
    message_id: str
    asked_at: datetime
    chapter_id: str | None = None


@dataclass(frozen=True, slots=True)
class TutoringAnswered:
    """助教完成一次答疑回复。"""

    event_id: str
    student_id: str
    conversation_id: str
    message_id: str
    answered_at: datetime
    chapter_id: str | None = None


#: 学情消费者接受的全部事件。新增事件时必须同时补充消费者分支和测试。
AnalyticsEvent = (
    StudentSeen
    | CourseEnrolled
    | VideoAvailable
    | VideoCompleted
    | AnswerGraded
    | TutoringAsked
    | TutoringAnswered
)
