"""practice 域契约：/practice/* 共 6 个接口（组员1 实现）。"""

from __future__ import annotations

from api.contracts.common import ContractModel, GradeResultDTO, QuestionDTO


class AvailableVideo(ContractModel):
    """可选视频。"""

    video_id: str
    title: str
    duration_seconds: int = 0
    duration_minutes: int = 0
    content_length: int = 0
    has_content: bool = False
    completed: bool = False


class AvailableVideosResponse(ContractModel):
    """GET /practice/available-videos 响应。"""

    videos: list[AvailableVideo] = []


class VideoRef(ContractModel):
    """练习引用的视频（仅 videoId）。"""

    video_id: str


class ChapterExamVideoRef(ContractModel):
    """章节考试引用的视频（videoId + title + summary）。"""

    video_id: str
    title: str | None = None
    summary: str | None = None


class PracticeStartRequest(ContractModel):
    """发起自主练习。

    D-01：练习准入时长由前端校验（45–120 分钟），后端不重复校验。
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


class PracticeStartResponse(ContractModel):
    """发起练习/考试响应。"""

    practice_id: str
    session_type: str
    total_score: float | None = None
    full_score: float = 100
    questions: list[QuestionDTO] = []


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
    questions: list[QuestionDTO] = []
    answers: list[GradeResultDTO] = []
