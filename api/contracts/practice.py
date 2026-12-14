"""practice 域契约：/practice/* 共 6 个接口（组员1 实现）。"""

from __future__ import annotations

from pydantic import field_serializer

from api.contracts.common import ContractModel, GradeResultDTO, QuestionDTO, ReferenceAnswer


class AvailableVideo(ContractModel):
    """可选视频（02 文档 §6.4）。

    D-14：videoId 是**字符串**（上游雪花 ID 2038618714734256130，超 JS 安全整数）。
    D-15：durationSeconds 是**浮点秒**；durationMinutes = durationSeconds / 60，不取整。
    """

    video_id: str
    title: str
    duration_seconds: float = 0
    duration_minutes: float = 0
    content_length: int = 0
    has_content: bool = False
    completed: bool = False


class AvailableVideosResponse(ContractModel):
    """GET /practice/available-videos 响应。"""

    videos: list[AvailableVideo] = []


class VideoRef(ContractModel):
    """练习引用的视频（仅 videoId，字符串）。"""

    video_id: str


class ChapterExamVideoRef(ContractModel):
    """章节考试引用的视频（videoId + title + summary）。"""

    video_id: str
    title: str | None = None
    summary: str | None = None


class PracticeStartRequest(ContractModel):
    """发起自主练习。

    D-01：练习准入时长由前端校验（45–120 分钟），后端不重复校验。
    D-14：courseId / videos[].videoId 均为外部透传字符串。
    """

    student_id: str
    course_id: str
    course_title: str | None = None
    course_document: str | None = None
    videos: list[VideoRef] = []


class ChapterExamRequest(ContractModel):
    """发起章节考试。"""

    student_id: str
    chapter_id: str
    course_id: str
    course_title: str | None = None
    videos: list[ChapterExamVideoRef] = []


class PracticeAnswerDTO(GradeResultDTO):
    """练习详情里的作答记录：判分结果 + 学生原始作答。

    依据 02 文档 §6.4：GET /practice/{practiceId} 的 responses.answers[] 带
    answer 字段（回顾页要展示学生当时怎么答的），而 /practice/submit 的
    results[] 不带 answer —— 两者形状不同，不能共用同一个模型。
    """

    answer: object = None


class PracticeQuestionDTO(QuestionDTO):
    """练习题面附带核题降级提示，其他领域题目契约沿用原结构。"""

    review_degraded: bool = False

    @field_serializer("reference_answer")
    def serialize_reference(self, answer: ReferenceAnswer) -> dict:
        return answer.model_dump(exclude_none=True)


class PracticeStartResponse(ContractModel):
    """发起练习/考试响应。

    代码契约：发卷时 questions[].referenceAnswer 为空对象、explanation 为空字符串、
    blanks 为 null；完整答案与解析在交卷后由 GET /practice/{practiceId} 返回。
    该行为以当前代码为准，docs/02 尚未同步（02 归组长维护）。
    """

    practice_id: str
    session_type: str
    total_score: float | None = None
    full_score: float = 100
    questions: list[PracticeQuestionDTO] = []
    difficulty_distribution: dict[str, int] = {}


class PracticeAnswerInput(ContractModel):
    """学生作答。"""

    question_id: str
    answer: object = None


class PracticeSubmitRequest(ContractModel):
    """提交判分。"""

    practice_id: str
    answers: list[PracticeAnswerInput] = []


class PracticeSubmitResponse(ContractModel):
    """判分响应；totalScore 为百分制（D-03），保留 1 位小数。"""

    practice_id: str
    total_score: float
    full_score: float = 100
    correct_count: int = 0
    question_count: int = 0
    results: list[GradeResultDTO] = []


class PracticeHistoryItem(ContractModel):
    """练习/考试记录条目。"""

    practice_id: str
    session_type: str
    course_title: str | None = None
    started_at: str | None = None
    submitted_at: str | None = None
    total_score: float | None = None
    full_score: float = 100
    correct_count: int = 0
    question_count: int = 0
    status: str


class PracticeHistoryResponse(ContractModel):
    """分页的练习/考试记录。"""

    items: list[PracticeHistoryItem] = []
    total: int = 0
    page: int = 1
    page_size: int = 20


class PracticePendingResponse(ContractModel):
    """进入练习/考试页时查询是否还有待提交试卷。"""

    has_pending: bool = False


class PracticeDetailResponse(ContractModel):
    """练习详情 / 回顾。"""

    practice_id: str
    student_id: str
    session_type: str
    course_id: str | None = None
    course_title: str | None = None
    chapter_id: str | None = None
    video_ids: list[str] = []
    status: str
    total_score: float | None = None
    full_score: float = 100
    questions: list[PracticeQuestionDTO] = []
    answers: list[PracticeAnswerDTO] = []
    difficulty_distribution: dict[str, int] = {}
