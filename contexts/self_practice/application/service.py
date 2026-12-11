"""组员 1 的练习、考试和作答用例。"""

import json
import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from contexts.self_practice.domain.material_source import CourseMaterial, MaterialReader
from contexts.self_practice.domain.ports import GradingPort, QuestionGenerationPort
from contexts.self_practice.domain.rules import DAILY_LIMITS, percentage
from shared.common.exception.base import (
    BadRequestException,
    ConflictException,
    ContentMissingException,
    InternalErrorException,
)
from shared.common.util.date_util import to_iso, utcnow
from shared.common.util.id_util import new_answer_id, new_practice_id, new_question_id
from shared.infrastructure.observability.logging import get_logger

if TYPE_CHECKING:
    from contexts.self_practice.infrastructure.repository import PracticeRepository

logger = get_logger(__name__)
DEGRADED_PREFIX = "[GRADING_DEGRADED]"


def question_payload(row, *, reveal: bool = True) -> dict:
    """将题目存储结构还原成冻结契约的题面。"""
    content = row.content or {}
    reference = row.reference_answer or {}
    return {
        "question_id": row.id,
        "question_type": row.question_type,
        "video_id": row.video_id,
        "stem": content["stem"],
        "options": content.get("options"),
        "code": content.get("code"),
        "scenario": content.get("scenario"),
        "blanks": reference.get("values") if reveal else None,
        "reference_answer": reference if reveal else {},
        "explanation": (row.explanation or "") if reveal else "",
    }


def history_item(practice) -> dict:
    return {
        "practice_id": practice.id,
        "session_type": practice.session_type,
        "course_title": practice.course_title,
        "started_at": to_iso(practice.started_at),
        "submitted_at": to_iso(practice.submitted_at),
        "total_score": practice.total_score,
        "full_score": practice.full_score,
        "correct_count": practice.correct_count,
        "question_count": practice.question_count,
        "status": practice.status,
    }


class PracticeService:
    """依赖冻结的生成与批改端口，事务交给同一个练习仓储。"""

    def __init__(
        self,
        repo: "PracticeRepository",
        generation: QuestionGenerationPort,
        grading: GradingPort,
        clean_content: Callable[[str], str],
        materials: MaterialReader | None = None,
    ):
        self.repo = repo
        self.generation = generation
        self.grading = grading
        self.clean_content = clean_content
        self.materials = materials

    def _source_rows(self, student_id: str, course_id: str, cached: list) -> list[CourseMaterial]:
        """用外部字段覆盖课程素材，外部不可用时才回退至共享只读缓存。"""
        if self.materials is not None:
            try:
                return self.materials.materials_for(student_id, course_id)
            except InternalErrorException:
                if not cached:
                    raise
                logger.warning("course_source_fallback", course_id=course_id)
        return [
            CourseMaterial(
                video_id=row.id,
                chapter_id=row.chapter_id or "",
                title=row.title,
                duration_seconds=float(row.duration_seconds),
                course_document=row.course_document or "",
                summary=row.summary or "",
            )
            for row in cached
        ]

    def _available_rows(self, student_id: str, course_id: str) -> list[CourseMaterial]:
        """完成资格由本地进度记录决定，外部素材仅提供展示和出题字段。"""
        completed = self.repo.videos(course_id, completed_by=student_id)
        ids = {row.id for row in completed}
        return [row for row in self._source_rows(student_id, course_id, completed) if row.video_id in ids]

    def available(self, student_id: str, course_id: str) -> dict:
        self.repo.course(student_id, course_id)
        return {
            "videos": [
                {
                    "video_id": row.video_id,
                    "title": row.title,
                    "duration_seconds": float(row.duration_seconds),
                    "duration_minutes": float(row.duration_seconds) / 60,
                    "content_length": len(row.course_document or ""),
                    "has_content": bool((row.course_document or "").strip()),
                    "completed": True,
                }
                for row in self._available_rows(student_id, course_id)
            ]
        }

    def start(self, student_id: str, course_id: str, ids: list[str], supplied_document: str | None) -> dict:
        """校验已完成的所选素材，并保留逐条文本用于题目归属。"""
        course = self.repo.course(student_id, course_id)
        if not ids or len(ids) != len(set(ids)):
            raise BadRequestException("请选择视频，且视频不得重复")
        available = {row.video_id: row for row in self._available_rows(student_id, course_id)}
        if any(video_id not in available for video_id in ids):
            raise BadRequestException("视频不属于该课程或尚未学完")
        selected = [available[video_id] for video_id in ids]
        chapters = {row.chapter_id for row in selected}
        if len(chapters) != 1 or "" in chapters:
            raise BadRequestException("请选择同一章节内的已完成视频")
        documents = [row.course_document or "" for row in selected]
        if len(selected) == 1 and supplied_document and supplied_document.strip():
            documents = [supplied_document]
        elif supplied_document and re.sub(r"\s+", "", supplied_document) != re.sub(
            r"\s+", "", "".join(documents)
        ):
            logger.warning("content_mismatch", course_id=course_id)
            raise BadRequestException("请求课件与逐视频素材不一致，请刷新课程内容")
        materials = [
            {"videoId": row.video_id, "courseDocument": document}
            for row, document in zip(selected, documents, strict=True)
            if document.strip()
        ]
        if not materials:
            raise ContentMissingException("视频暂无出题内容")
        return self._create(student_id, course_id, course.name, chapters.pop(), "practice", materials)

    def exam(self, student_id: str, course_id: str, chapter_id: str, supplied: list[dict]) -> dict:
        """以课程为考试范围，过滤没有摘要的素材。"""
        course = self.repo.course(student_id, course_id)
        rows = self._source_rows(student_id, course_id, self.repo.videos(course_id))
        cached = {row.video_id: row for row in rows}
        if not cached or {row.chapter_id for row in cached.values()} != {chapter_id}:
            raise BadRequestException("课程章节与课程视频不一致")
        incoming = {item["video_id"]: item for item in supplied}
        if len(incoming) != len(supplied) or any(video_id not in cached for video_id in incoming):
            raise BadRequestException("考试视频重复或不属于该课程")
        materials = []
        for row in cached.values():
            item = incoming.get(row.video_id, {}) if self.materials is None else {}
            summary = item.get("summary") or row.summary or ""
            if summary.strip():
                materials.append(
                    {"videoId": row.video_id, "title": item.get("title") or row.title, "summary": summary}
                )
        if not materials:
            raise ContentMissingException("该章节暂无可考内容")
        return self._create(student_id, course_id, course.name, chapter_id, "chapter_exam", materials)

    def _create(self, student_id, course_id, course_title, chapter_id, mode, materials) -> dict:
        practice_id = new_practice_id()
        video_ids = [item["videoId"] for item in materials]
        practice = self.repo.new_session(
            id=practice_id,
            student_id=student_id,
            course_id=course_id,
            course_title=course_title,
            chapter_id=chapter_id,
            session_type=mode,
            video_ids=video_ids,
            status="in_progress",
            question_count=0,
        )
        self.repo.reserve(practice)
        try:
            if mode == "practice":
                content = "\n".join(item["courseDocument"] for item in materials)
                plan = self.generation.plan_counts(len(re.sub(r"\s+", "", self.clean_content(content))))
                generated = self.generation.generate(content, plan, materials)
            else:
                generated = self.generation.generate_chapter_exam(materials)
            if not generated:
                raise ContentMissingException("暂无可用题目，请确认课程素材后重试")
            if any(question.video_id not in video_ids for question in generated):
                raise InternalErrorException("生成题目的来源无效")
            rows = [
                self.repo.new_question(
                    id=new_question_id(),
                    practice_id=practice_id,
                    video_id=question.video_id,
                    question_type=question.question_type,
                    content={
                        "stem": question.stem,
                        "options": question.options,
                        "code": question.code,
                        "scenario": question.scenario,
                        "_position": index,
                    },
                    reference_answer=question.reference_answer,
                    explanation=question.explanation,
                )
                for index, question in enumerate(generated)
            ]
            self.repo.write_questions(practice, rows)
        except Exception:
            self.repo.release(practice_id)
            raise
        return {
            "practice_id": practice_id,
            "session_type": mode,
            "questions": [question_payload(row) for row in rows],
        }

    def submit(self, student_id: str, practice_id: str, answers: list[dict]) -> dict:
        """锁定会话后判分。同一会话只能写入一次结果。"""
        with self.repo.session.begin():
            practice = self.repo.owned(practice_id, student_id, lock=True)
            if practice.status == "submitted":
                raise ConflictException("该试卷已提交")
            rows = self.repo.questions(practice_id)
            answer_by_id = {item["question_id"]: item.get("answer") for item in answers}
            if len(answer_by_id) != len(answers) or not answer_by_id.keys() <= {row.id for row in rows}:
                raise BadRequestException("作答含重复题目或不属于当前试卷的题目")
            grades = self.grading.grade([question_payload(row) for row in rows], answers)
            by_id = {grade.question_id: grade for grade in grades}
            if len(grades) != len(rows) or by_id.keys() != {row.id for row in rows}:
                raise InternalErrorException("批改结果与试卷题目不一致")
            results = [dict(by_id[row.id].model_dump(), explanation=row.explanation) for row in rows]
            self.repo.store_answers(
                [
                    {
                        "id": new_answer_id(),
                        "practice_id": practice_id,
                        "question_id": row.id,
                        "student_id": student_id,
                        "answer_content": answer_by_id.get(row.id),
                        "is_correct": by_id[row.id].is_correct,
                        "score": by_id[row.id].score,
                        "feedback": by_id[row.id].feedback,
                    }
                    for row in rows
                ]
            )
            practice.total_score = percentage([grade.score for grade in grades], len(rows))
            practice.correct_count = sum(grade.is_correct for grade in grades)
            practice.status = "submitted"
            practice.submitted_at = utcnow()
            return {
                "practice_id": practice_id,
                "total_score": practice.total_score,
                "full_score": practice.full_score,
                "correct_count": practice.correct_count,
                "question_count": len(rows),
                "results": results,
            }

    def history(self, student_id: str, mode: str | None, page: int, size: int) -> dict:
        if mode is not None and mode not in DAILY_LIMITS:
            raise BadRequestException("sessionType 无效")
        rows, count = self.repo.history(student_id, mode, page, size)
        return {"items": [history_item(row) for row in rows], "total": count, "page": page, "page_size": size}

    def detail(self, student_id: str, practice_id: str) -> dict:
        practice = self.repo.owned(practice_id, student_id)
        questions = self.repo.questions(practice_id)
        submitted = practice.status == "submitted"
        stored = (
            {answer.question_id: answer for answer in self.repo.answers(practice_id)} if submitted else {}
        )
        answers = []
        for question in questions:
            if answer := stored.get(question.id):
                feedback = answer.feedback or ""
                answers.append(
                    {
                        "question_id": question.id,
                        "answer": answer.answer_content,
                        "is_correct": answer.is_correct,
                        "score": answer.score,
                        "feedback": feedback,
                        "error_code": "50003" if feedback.startswith(DEGRADED_PREFIX) else None,
                        "explanation": question.explanation,
                        "reference": json.dumps(question.reference_answer, ensure_ascii=False),
                    }
                )
        return {
            **history_item(practice),
            "student_id": student_id,
            "course_id": practice.course_id,
            "chapter_id": practice.chapter_id,
            "video_ids": practice.video_ids or [],
            "questions": [question_payload(question, reveal=submitted) for question in questions],
            "answers": answers,
        }
