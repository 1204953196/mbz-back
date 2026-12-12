"""用内存仓储验证应用编排。MySQL 行锁另在实库验收。"""

from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.domain.material_source import CourseMaterial
from contexts.self_practice.domain.ports import GradeResult, Question, QuestionPlan
from contexts.self_practice.domain.rules import percentage
from shared.common.exception.base import (
    BadRequestException,
    ConflictException,
    GradingDegradedException,
    ContentMissingException,
    DailyQuotaExceededException,
    InternalErrorException,
    NotFoundException,
    UnauthorizedException,
)


class MemoryRepository:
    """仅模拟持久化端口，方便断言成功和失败时的记录变化。"""

    def __init__(self):
        self.session = SimpleNamespace(begin=nullcontext)
        self.sessions = {}
        self.papers = {}
        self.submissions = []
        self.current_session = None
        self.sources = [
            SimpleNamespace(
                id="2038618714734256130",
                chapter_id="chapter",
                course_document="第一段教材",
                summary="第一段摘要",
                title="第一段",
                duration_seconds=2710.125,
            ),
            SimpleNamespace(
                id="2038618714734256131",
                chapter_id="chapter",
                course_document="第二段教材",
                summary="",
                title="第二段",
                duration_seconds=23.5,
            ),
        ]

    @staticmethod
    def course(student_id, course_id):
        return SimpleNamespace(name="示例课程")

    def current(self, student_id, mode):
        return self.current_session

    def check_quota(self, student_id, mode):
        return None

    def videos(self, course_id, *, completed_by=None):
        return self.sources

    @staticmethod
    def new_session(**fields):
        return SimpleNamespace(
            **fields,
            started_at=datetime(2026, 12, 10, 16),
            submitted_at=None,
            full_score=100,
            total_score=None,
            correct_count=0,
        )

    @staticmethod
    def new_question(**fields):
        return SimpleNamespace(**fields)

    def reserve(self, practice):
        self.sessions[practice.id] = practice

    def write_questions(self, practice, rows):
        self.papers[practice.id] = rows
        practice.question_count = len(rows)

    def release(self, practice_id):
        del self.sessions[practice_id]

    def owned(self, practice_id, student_id, *, lock=False):
        practice = self.sessions.get(practice_id)
        if not practice or practice.student_id != student_id:
            raise NotFoundException()
        return practice

    def questions(self, practice_id):
        return self.papers[practice_id]

    def answers(self, practice_id):
        return [SimpleNamespace(**row) for row in self.submissions if row["practice_id"] == practice_id]

    def store_answers(self, rows):
        self.submissions.extend(rows)


@pytest.fixture
def practice_setup():
    repo = MemoryRepository()
    paper = [
        Question(
            question_type="multi_choice",
            video_id=repo.sources[0].id,
            stem=f"题干 {i}",
            options=[],
            blanks=[],
            reference_answer={"indexes": [0]},
        )
        for i in range(2)
    ]
    generation = Mock()
    generation.plan_counts.return_value = QuestionPlan(multi_choice=2)
    generation.generate.return_value = paper
    generation.generate_chapter_exam.return_value = paper
    grading = Mock()
    service = PracticeService(repo, generation, grading, str.strip)
    return repo, service, generation, grading


def test_practice_submit_and_review(practice_setup):
    repo, service, generation, grading = practice_setup
    source_ids = [row.id for row in repo.sources]
    available = service.available("student", "course")["videos"]
    assert available[0]["duration_seconds"] == 2710.125
    start = service.start("student", "course", source_ids, "第一段教材\n第二段教材")
    practice_id = start["practice_id"]
    first, second = [question["question_id"] for question in start["questions"]]
    assert all(
        question["reference_answer"] == {} and question["explanation"] == "" and question["blanks"] is None
        for question in start["questions"]
    )
    assert service.detail("student", practice_id)["questions"][0]["reference_answer"] == {}
    assert generation.generate.call_args.args[2][1]["videoId"] == source_ids[1]
    grading.grade.return_value = [
        GradeResult(question_id=first, is_correct=True, score=1),
        GradeResult(question_id=second, is_correct=False, score=0, feedback="未作答"),
    ]
    result = service.submit("student", practice_id, [{"question_id": first, "answer": [0]}])
    assert result["total_score"] == 50
    assert result["correct_count"] == 1
    assert [row["answer_content"] for row in repo.submissions] == [[0], None]
    detail = service.detail("student", practice_id)
    assert detail["questions"][0]["reference_answer"] == {"indexes": [0]}
    assert detail["answers"][0]["answer"] == [0]
    with pytest.raises(NotFoundException):
        service.detail("other", practice_id)
    with pytest.raises(ConflictException):
        service.submit("student", practice_id, [])
    assert grading.grade.call_count == 1


def test_mismatched_multisource_document_stops_before_generation(practice_setup):
    repo, service, generation, _ = practice_setup
    with pytest.raises(BadRequestException, match="不一致"):
        service.start("student", "course", [row.id for row in repo.sources], "不对应原素材")
    assert not repo.sessions
    generation.generate.assert_not_called()


def test_exam_filters_empty_summaries_and_releases_failed_reservation(practice_setup):
    repo, service, generation, _ = practice_setup
    generation.generate_chapter_exam.return_value = []
    with pytest.raises(ContentMissingException):
        service.exam("student", "course", "chapter", [])
    assert not repo.sessions
    generation.generate_chapter_exam.assert_called_once_with(
        [
            {"videoId": repo.sources[0].id, "title": "第一段", "summary": "第一段摘要"},
        ]
    )


def test_quota_rejection_prevents_model_call(practice_setup, monkeypatch):
    repo, service, generation, _ = practice_setup
    monkeypatch.setattr(repo, "reserve", Mock(side_effect=DailyQuotaExceededException()))
    with pytest.raises(DailyQuotaExceededException):
        service.exam("student", "course", "chapter", [])
    generation.generate_chapter_exam.assert_not_called()


def test_percentage_respects_actual_question_count():
    assert percentage([1, 0.5, 0], 3) == 50
    assert percentage([1], 3) == 33.3


def test_external_course_document_and_summary_flow_to_the_right_use_case(practice_setup):
    repo, service, generation, _ = practice_setup
    video_id = repo.sources[0].id
    service.materials = Mock()
    service.materials.materials_for.return_value = [
        CourseMaterial(video_id, "chapter", "上游标题", 45.125, "上游课件", "上游摘要"),
        CourseMaterial("not-completed", "chapter", "未学完", 15.0, "其他教材", ""),
    ]
    listing = service.available("student", "course")["videos"]
    assert [(row["video_id"], row["duration_seconds"]) for row in listing] == [
        (video_id, 45.125), ("not-completed", 15.0)
    ]
    service.start("student", "course", [video_id, "not-completed"], None)
    assert generation.generate.call_args.args[0] == "上游课件\n其他教材"
    service.exam("student", "course", "chapter", [])
    generation.generate_chapter_exam.assert_called_once_with(
        [
            {"videoId": video_id, "title": "上游标题", "summary": "上游摘要"},
        ]
    )


def test_grading_failure_keeps_paper_open_until_retry_succeeds(practice_setup):
    repo, service, _, grading = practice_setup
    paper = service.start("student", "course", [repo.sources[0].id], None)
    first, second = [question["question_id"] for question in paper["questions"]]
    answers = [{"question_id": first, "answer": [0]}]
    grading.grade.return_value = [
        GradeResult(
            question_id=first,
            is_correct=False,
            score=0,
            feedback="批改异常，已转人工",
            error_code="50003",
        ),
        GradeResult(question_id=second, is_correct=True, score=1),
    ]
    with pytest.raises(GradingDegradedException):
        service.submit("student", paper["practice_id"], answers)
    assert not repo.submissions
    detail = service.detail("student", paper["practice_id"])
    assert detail["status"] == "in_progress"
    assert detail["total_score"] is None
    assert not detail["answers"]
    grading.grade.return_value = [
        GradeResult(question_id=first, is_correct=True, score=1),
        GradeResult(question_id=second, is_correct=False, score=0),
    ]
    result = service.submit("student", paper["practice_id"], answers)
    assert result["total_score"] == 50
    assert result["correct_count"] == 1
    assert len(repo.submissions) == 2
    with pytest.raises(ConflictException):
        service.submit("student", paper["practice_id"], answers)


def test_rejects_gaps_and_cross_chapter_selection_before_generation(practice_setup):
    _, service, generation, _ = practice_setup
    service.materials = Mock()
    service.materials.materials_for.return_value = [
        CourseMaterial(video_id, chapter, video_id, 1000.0, "正文", "")
        for video_id, chapter in [("1", "a"), ("2", "a"), ("3", "a"), ("4", "b")]
    ]
    with pytest.raises(BadRequestException, match="连续"):
        service.start("student", "course", ["1", "3"], None)
    with pytest.raises(BadRequestException, match="同一章节"):
        service.start("student", "course", ["3", "4"], None)
    generation.generate.assert_not_called()


def test_source_network_failure_falls_back_but_invalid_token_does_not(practice_setup):
    _, service, _, _ = practice_setup
    service.materials = Mock()
    service.materials.materials_for.side_effect = InternalErrorException("课程平台接口不可用")
    assert len(service.available("student", "course")["videos"]) == 2
    service.materials.materials_for.side_effect = UnauthorizedException("登录已失效")
    with pytest.raises(UnauthorizedException):
        service.available("student", "course")


def test_start_resumes_existing_in_progress_paper_without_generating(practice_setup):
    repo, service, generation, _ = practice_setup
    existing = repo.new_session(
        id="pr_resume",
        student_id="student",
        course_id="course",
        course_title="示例课程",
        chapter_id="chapter",
        session_type="practice",
        video_ids=[repo.sources[0].id],
        status="in_progress",
        question_count=1,
    )
    repo.sessions[existing.id] = existing
    repo.current_session = existing
    repo.papers[existing.id] = [
        SimpleNamespace(
            id="q_existing",
            question_type="multi_choice",
            video_id=repo.sources[0].id,
            content={"stem": "已有题目", "options": []},
            reference_answer={"indexes": [0]},
            explanation="解析",
        )
    ]
    defer = Mock()
    result = service.start("student", "course", [repo.sources[0].id], None, defer=defer)
    assert result["practice_id"] == "pr_resume"
    assert result["questions"][0]["reference_answer"] == {}
    generation.generate.assert_not_called()
    defer.assert_not_called()


def test_jobs_path_checks_quota_before_enqueue(practice_setup):
    repo, service, generation, _ = practice_setup
    repo.check_quota = Mock(side_effect=DailyQuotaExceededException())
    defer = Mock()
    with pytest.raises(DailyQuotaExceededException):
        service.start("student", "course", [repo.sources[0].id], None, defer=defer)
    defer.assert_not_called()
    generation.generate.assert_not_called()


def test_current_rejects_invalid_session_type_and_returns_in_progress(practice_setup):
    repo, service, _, _ = practice_setup
    existing = repo.new_session(
        id="pr_current",
        student_id="student",
        course_id="course",
        course_title="示例课程",
        chapter_id="chapter",
        session_type="practice",
        video_ids=[],
        status="in_progress",
        question_count=1,
    )
    repo.sessions[existing.id] = existing
    repo.current_session = existing
    repo.papers[existing.id] = []
    assert service.current("student", "practice")["practice_id"] == "pr_current"
    with pytest.raises(BadRequestException):
        service.current("student", "invalid")


def test_exam_aggregates_summaries_across_chapters(practice_setup):
    repo, service, generation, _ = practice_setup
    repo.sources[0].chapter_id = "chapter-a"
    repo.sources[1].chapter_id = "chapter-b"
    repo.sources[1].summary = "第二段摘要"
    generation.generate_chapter_exam.return_value = [
        Question(
            question_type="multi_choice",
            video_id=repo.sources[0].id,
            stem="跨章题目",
            options=[],
            blanks=[],
            reference_answer={"indexes": [0]},
        )
    ]
    service.exam("student", "course", "chapter-a", [])
    generation.generate_chapter_exam.assert_called_once_with(
        [
            {"videoId": repo.sources[0].id, "title": "第一段", "summary": "第一段摘要"},
            {"videoId": repo.sources[1].id, "title": "第二段", "summary": "第二段摘要"},
        ]
    )


def test_exam_reports_content_missing_for_empty_course(practice_setup):
    repo, service, generation, _ = practice_setup
    repo.sources = []
    with pytest.raises(ContentMissingException):
        service.exam("student", "course", "chapter", [])
    generation.generate_chapter_exam.assert_not_called()
