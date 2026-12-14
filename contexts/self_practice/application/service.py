"""组员 1 的练习、考试和作答用例。"""

import json
import re
from collections import Counter
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
from time import monotonic
from types import SimpleNamespace
from typing import TYPE_CHECKING

from contexts.self_practice.domain.material_source import CourseMaterial, MaterialReader
from contexts.self_practice.domain.ports import GradeResult, GradingPort, QuestionGenerationPort
from contexts.self_practice.domain.rules import DAILY_LIMITS, percentage
from shared.common.exception.base import (
    BadRequestException,
    ConflictException,
    ContentMissingException,
    GradingDegradedException,
    InternalErrorException,
    LLMInvalidOutputException,
)
from shared.common.util.date_util import to_iso, utcnow
from shared.common.util.id_util import new_answer_id, new_practice_id, new_question_id
from shared.infrastructure.observability.logging import get_logger

if TYPE_CHECKING:
    from contexts.self_practice.infrastructure.repository import PracticeRepository

logger = get_logger(__name__)
DEGRADED_FEEDBACK = "批改异常，已转人工"
LEGACY_DEGRADED_PREFIX = "[GRADING_DEGRADED]"


def question_payload(row, *, reveal: bool = True) -> dict:
    """将题目存储结构还原成冻结契约的题面。"""
    content = row.content or {}
    reference = row.reference_answer or {}
    teaching = (content.get("_snapshot") or {}).get("teaching") or {}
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
        "review_degraded": bool(content.get("review_degraded")),
        "difficulty": teaching.get("observed"),
        "explanation": (row.explanation or "") if reveal else "",
    }


def difficulty_distribution(rows) -> dict[str, int]:
    return dict(
        Counter(
            (((row.content or {}).get("_snapshot") or {}).get("teaching") or {}).get("observed", "未知")
            for row in rows
        )
    )


def grading_payload(row) -> dict:
    """只在内部批改时读取新卷快照。旧记录没有快照，继续使用原参考要点。"""
    question = question_payload(row)
    if "_snapshot" in row.content:
        snapshot = row.content["_snapshot"]
        if not isinstance(snapshot, dict) or snapshot.get("version") != 1 or snapshot.get("full_score") != 1:
            raise InternalErrorException("题目评分快照无效")
        question["full_score"] = snapshot["full_score"]
        if row.question_type in ("short_answer", "scenario"):
            question["rubric"] = snapshot.get("rubric")
    return question


def _publishable(grade: GradeResult, question: dict, answer: object) -> bool:
    if grade.error_code or grade.is_correct != (grade.score == 1):
        return False
    if question["question_type"] in ("multi_choice", "code_fill"):
        return grade.score in (0, 1)
    needs_dimensions = question.get("rubric") and isinstance(answer, str) and answer.strip()
    if needs_dimensions and not getattr(grade, "dimension_scores", None):
        return False
    return grade.score in (0, 0.5, 1)


def _half_score(value) -> float | None:
    """旧记录可能在规则调整前落库，读取时统一按 0.5 分粒度展示。"""
    if value is None:
        return None
    return float((Decimal(str(value)) * 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP) / 2)


def history_item(practice) -> dict:
    return {
        "practice_id": practice.id,
        "session_type": practice.session_type,
        "course_title": practice.course_title,
        "started_at": to_iso(practice.started_at),
        "submitted_at": to_iso(practice.submitted_at),
        "total_score": _half_score(practice.total_score),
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
        """读取课程课件。来源 ID 沿用契约字段，练习准入不查学习进度。"""
        return self._source_rows(student_id, course_id, self.repo.videos(course_id))

    def _course_title(
        self, student_id: str, course_id: str, supplied: str | None = None
    ) -> str:
        """真实会话用上游已购列表校验归属；本地缓存只服务演示与离线数据。"""
        if self.materials is not None:
            resolver = getattr(self.materials, "course_title", None)
            if callable(resolver):
                try:
                    title = resolver(student_id, course_id)
                except InternalErrorException:
                    # 课程列表暂时不可用时，仍允许回落到本地同步缓存。
                    logger.warning("course_title_source_fallback", course_id=course_id)
                else:
                    if isinstance(title, str) and title.strip():
                        return title.strip()
        if supplied and supplied.strip():
            return supplied.strip()
        return self.repo.course(student_id, course_id).name

    def available(self, student_id: str, course_id: str) -> dict:
        self._course_title(student_id, course_id)
        return {
            "videos": [
                {
                    "video_id": row.video_id,
                    "title": row.title,
                    "duration_seconds": float(row.duration_seconds),
                    "duration_minutes": float(row.duration_seconds) / 60,
                    "content_length": len(row.course_document or ""),
                    "has_content": bool((row.course_document or "").strip()),
                    # 冻结字段保留供旧客户端读取，当前列表不依据进度筛选。
                    "completed": True,
                }
                for row in self._available_rows(student_id, course_id)
            ]
        }

    def current(self, student_id: str, mode: str) -> dict | None:
        """返回最近一份未交卷试卷，供前端刷新后恢复。"""
        if mode not in DAILY_LIMITS:
            raise BadRequestException("sessionType 无效")
        practice = self.repo.current(student_id, mode)
        return self.detail(student_id, practice.id) if practice is not None else None

    def pending(self, student_id: str, mode: str) -> bool:
        """轻量查询是否还有未交卷试卷；不加载题目详情。"""
        if mode not in DAILY_LIMITS:
            raise BadRequestException("sessionType 无效")
        return self.repo.current(student_id, mode) is not None

    def _resume(
        self, student_id: str, mode: str, course_id: str, chapter_id: str | None = None
    ) -> dict | None:
        """已有同课程未交卷试卷时直接复用，避免刷新后重复占额度。"""
        existing = self.repo.current(student_id, mode)
        if existing is None:
            return None
        if existing.course_id != course_id:
            raise ConflictException("存在未交卷的练习/考试，请先完成或提交")
        if mode == "chapter_exam" and existing.chapter_id != chapter_id:
            raise ConflictException("其他章节有未交卷的考试，请先继续并提交原卷")
        logger.info("practice_resumed", session_type=mode, practice_id=existing.id)
        return self.detail(student_id, existing.id)

    def start(
        self,
        student_id: str,
        course_id: str,
        ids: list[str],
        supplied_document: str | None,
        *,
        defer: Callable[[dict], dict] | None = None,
        course_title: str | None = None,
    ) -> dict:
        """校验所选课件的课程及章节归属，保留逐条文本用于题目溯源。"""
        course_name = self._course_title(student_id, course_id, course_title)
        if defer is not None:
            resumed = self._resume(student_id, "practice", course_id)
            if resumed is not None:
                return resumed
            self.repo.check_quota(student_id, "practice")
        if not ids or len(ids) != len(set(ids)):
            raise BadRequestException("请选择课件，且课件不得重复")
        available = {row.video_id: row for row in self._available_rows(student_id, course_id)}
        if any(video_id not in available for video_id in ids):
            raise BadRequestException("课件不属于该课程")
        selected = [available[video_id] for video_id in ids]
        chapters = {row.chapter_id for row in selected}
        if len(chapters) != 1 or "" in chapters:
            raise BadRequestException("请选择同一章节内的课件")
        chapter_id = chapters.pop()
        # 以课程源顺序检查区间。即使客户端乱序提交，也按原课件顺序组卷。
        chapter_rows = [row for row in available.values() if row.chapter_id == chapter_id]
        positions = [index for index, row in enumerate(chapter_rows) if row.video_id in ids]
        if positions[-1] - positions[0] + 1 != len(positions):
            raise BadRequestException("请选择同一章节内连续的课件")
        selected = chapter_rows[positions[0] : positions[-1] + 1]
        documents = [row.course_document or "" for row in selected]
        if self.materials is None and len(selected) == 1 and supplied_document and supplied_document.strip():
            documents = [supplied_document]
        elif supplied_document and re.sub(r"\s+", "", supplied_document) != re.sub(
            r"\s+", "", "".join(documents)
        ):
            logger.warning("content_mismatch", course_id=course_id)
            raise BadRequestException("请求课件与逐视频素材不一致，请刷新课程内容")
        if any(not self.clean_content(document).strip() for document in documents):
            raise ContentMissingException("所选区间包含暂无正文的课件")
        materials = [
            {"videoId": row.video_id, "courseDocument": document}
            for row, document in zip(selected, documents, strict=True)
        ]
        return self._create(student_id, course_id, course_name, chapter_id, "practice", materials, defer)

    def exam(
        self,
        student_id: str,
        course_id: str,
        chapter_id: str,
        supplied: list[dict],
        *,
        defer: Callable[[dict], dict] | None = None,
        course_title: str | None = None,
    ) -> dict:
        """以课程源的章节归属为准，拒绝跨章引用并过滤空摘要。"""
        course_name = self._course_title(student_id, course_id, course_title)
        if defer is not None:
            resumed = self._resume(student_id, "chapter_exam", course_id, chapter_id)
            if resumed is not None:
                return resumed
            self.repo.check_quota(student_id, "chapter_exam")
        rows = self._source_rows(student_id, course_id, self.repo.videos(course_id))
        cached = {row.video_id: row for row in rows if chapter_id.strip() and row.chapter_id == chapter_id}
        if not cached:
            raise ContentMissingException("该章节暂无可考内容")
        incoming = {item["video_id"]: item for item in supplied}
        if len(incoming) != len(supplied) or any(video_id not in cached for video_id in incoming):
            raise BadRequestException("考试视频重复或不属于所选章节")
        materials = []
        for row in cached.values():
            item = incoming.get(row.video_id, {}) if self.materials is None else {}
            summary = item.get("summary") or row.summary or ""
            if self.clean_content(summary).strip():
                materials.append(
                    {
                        "videoId": row.video_id,
                        "title": item.get("title") or row.title,
                        "summary": summary,
                        "courseDocument": row.course_document or "",
                    }
                )
        if not materials:
            raise ContentMissingException("该章节暂无可考内容")
        return self._create(student_id, course_id, course_name, chapter_id, "chapter_exam", materials, defer)

    def _create(self, student_id, course_id, course_title, chapter_id, mode, materials, defer) -> dict:
        payload = dict(
            student_id=student_id,
            course_id=course_id,
            course_title=course_title,
            chapter_id=chapter_id,
            mode=mode,
            materials=materials,
        )
        return defer(payload) if defer is not None else self.generate_prepared(payload)

    @staticmethod
    def _pool_fingerprint(question) -> str:
        key = json.dumps(
            {
                "type": question.question_type,
                "stem": " ".join(str(question.stem or "").split()).rstrip("。？?"),
                "scenario": " ".join(str(getattr(question, "scenario", None) or "").split()),
                "code": (getattr(question, "code", None) or "").replace("\r\n", "\n").strip("\n"),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return sha256(key.encode()).hexdigest()

    @staticmethod
    def _pool_payload(question, teaching: dict) -> dict:
        return {
            "question_type": question.question_type,
            "video_id": getattr(question, "video_id", None),
            "stem": question.stem,
            "options": question.options,
            "code": getattr(question, "code", None),
            "blanks": getattr(question, "blanks", []),
            "scenario": getattr(question, "scenario", None),
            "reference_answer": question.reference_answer,
            "explanation": question.explanation,
            "review_degraded": False,
            "rubric": getattr(question, "rubric", None),
            "teaching": teaching,
        }

    def _pool_row(self, question, mode: str) -> dict | None:
        teaching = getattr(question, "teaching", None) or {}
        evidence = bool(teaching.get("evidence_verified") and teaching.get("source_refs"))
        semantic = bool(teaching.get("semantic_verified"))
        if getattr(question, "review_degraded", False) or not evidence:
            return None
        if mode == "chapter_exam" and not semantic:
            return None
        return {
            "question_type": question.question_type,
            "video_id": getattr(question, "video_id", None),
            "fingerprint": self._pool_fingerprint(question),
            "payload": self._pool_payload(question, teaching),
            "difficulty": teaching.get("observed"),
            "evidence_verified": True,
            "semantic_verified": semantic,
        }

    @staticmethod
    def _pool_question(payload: dict) -> SimpleNamespace:
        return SimpleNamespace(
            question_type=payload["question_type"],
            video_id=payload.get("video_id"),
            stem=payload["stem"],
            options=payload.get("options") or [],
            code=payload.get("code"),
            blanks=payload.get("blanks") or [],
            scenario=payload.get("scenario"),
            reference_answer=payload.get("reference_answer") or {},
            explanation=payload.get("explanation") or "",
            review_degraded=False,
            rubric=payload.get("rubric"),
            teaching=payload.get("teaching") or {},
        )

    def _fill_from_pool(
        self, mode: str, payload: dict, content: str, plan, generated: list, video_ids: list[str]
    ) -> list:
        """保存已审核题目进候选题池，并从池中补齐本卷缺额。"""
        resolver = getattr(self.generation, "expected_counts", None)
        if not callable(resolver) or not hasattr(self.repo, "take_pool"):
            return generated
        try:
            expected = resolver(mode, content, payload["materials"])
        except Exception:
            logger.warning("pool_expected_failed", session_type=mode)
            return generated
        if not isinstance(expected, dict):
            return generated
        expected = {str(k): int(v) for k, v in expected.items()}
        if mode == "practice" and plan is not None:
            expected.update(
                multi_choice=plan.multi_choice,
                short_answer=plan.short_answer,
                scenario=plan.scenario,
            )
        course_id = payload["course_id"]
        chapter_id = payload.get("chapter_id") or ""
        questions = list(generated)
        rows = [row for q in questions if (row := self._pool_row(q, mode)) is not None]
        if rows and hasattr(self.repo, "save_pool"):
            try:
                self.repo.save_pool(course_id, chapter_id, rows)
            except Exception:
                logger.warning("pool_save_failed", session_type=mode)
        counts = Counter(q.question_type for q in questions)
        exclude = {self._pool_fingerprint(q) for q in questions}
        require_semantic = mode == "chapter_exam"
        for kind, need in expected.items():
            missing = max(0, need - counts.get(kind, 0))
            if missing <= 0:
                continue
            try:
                taken = self.repo.take_pool(
                    course_id, chapter_id, kind, missing, exclude,
                    require_semantic=require_semantic,
                )
            except Exception:
                logger.warning("pool_take_failed", session_type=mode, question_type=kind)
                taken = []
            for data in taken:
                question = self._pool_question(data)
                refs = (getattr(question, "teaching", {}) or {}).get("source_refs") or []
                if question.video_id not in video_ids or any(
                    ref.get("video_id") not in video_ids for ref in refs
                ):
                    continue
                questions.append(question)
                exclude.add(self._pool_fingerprint(question))
                counts[kind] += 1
        shortages = {
            kind: need - counts.get(kind, 0)
            for kind, need in expected.items()
            if need > counts.get(kind, 0)
        }
        if shortages:
            raise LLMInvalidOutputException(f"题目数量不足，未发卷：{shortages}")
        return questions

    def generate_prepared(
        self,
        payload: dict,
        *,
        practice_id: str | None = None,
        shared_task: bool = False,
        resume_reservation: bool = True,
    ) -> dict:
        """用已验证的素材快照出题；任务恢复时复用同一卷号和额度占位。"""
        practice_id = practice_id or new_practice_id()
        materials = payload["materials"]
        mode = payload["mode"]
        student_id = payload["student_id"]
        video_ids = [item["videoId"] for item in materials]
        previous = (
            self.repo.reservation(practice_id, student_id)
            if shared_task and resume_reservation
            else None
        )
        if shared_task and previous is None:
            # 处理入队前一刻原任务刚完成的情况，已有卷优先于再次占额度。
            resumed = self._resume(student_id, mode, payload["course_id"], payload["chapter_id"])
            if resumed is not None:
                return resumed
        if previous is not None and previous.question_count:
            return self._paper(practice_id, mode, self.repo.questions(practice_id))
        practice = (
            previous
            if previous is not None
            else self.repo.new_session(
                id=practice_id,
                student_id=student_id,
                course_id=payload["course_id"],
                course_title=payload["course_title"],
                chapter_id=payload["chapter_id"],
                session_type=mode,
                video_ids=video_ids,
                status="in_progress",
                question_count=0,
            )
        )
        if previous is None:
            self.repo.reserve(practice)
        else:
            self.repo.session.rollback()
        started = monotonic()
        plan = None
        content = ""
        try:
            if mode == "practice":
                content = "\n".join(item["courseDocument"] for item in materials)
                plan = self.generation.plan_counts(len(re.sub(r"\s+", "", self.clean_content(content))))
                generated = self.generation.generate(content, plan, materials)
            else:
                generated = self.generation.generate_chapter_exam(materials)
            generated = self._fill_from_pool(
                mode, payload, content, plan, list(generated), video_ids
            )
            if not generated:
                raise ContentMissingException("暂无可用题目，请确认课程素材后重试")
            if any(question.video_id not in video_ids for question in generated):
                raise InternalErrorException("生成题目的来源无效")
            if any(
                q.question_type in ("short_answer", "scenario") and not getattr(q, "rubric", None)
                for q in generated
            ):
                raise LLMInvalidOutputException("主观题缺少评分标准，未占用次数，请重试")
            session_degraded = any(q.review_degraded for q in generated)
            if session_degraded:
                if mode == "chapter_exam":
                    raise LLMInvalidOutputException("章节考试必须通过完整审核")
                logger.warning(
                    "practice_review_degraded",
                    practice_id=practice_id,
                    question_count=sum(q.review_degraded for q in generated),
                )
            source_hash = sha256(
                json.dumps(
                    payload["materials"], sort_keys=True, ensure_ascii=False, separators=(",", ":")
                ).encode()
            ).hexdigest()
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
                        "_snapshot": {
                            "version": 1,
                            "session_review_degraded": session_degraded,
                            "teaching": {
                                k: v for k, v in getattr(question, "teaching", {}).items() if k != "focus"
                            },
                            "full_score": 1,
                            "source_sha256": source_hash,
                            "rubric": getattr(question, "rubric", None),
                        },
                        "review_degraded": question.review_degraded,
                    },
                    reference_answer=question.reference_answer,
                    explanation=question.explanation,
                )
                for index, question in enumerate(generated)
            ]
            self.repo.write_questions(practice, rows)
        except Exception as error:
            if not shared_task:
                self.repo.release(practice_id)
            logger.warning(
                "practice_generation_failed",
                session_type=mode,
                elapsed_ms=round((monotonic() - started) * 1000),
                error_type=type(error).__name__,
            )
            raise
        logger.info(
            "practice_generation_completed",
            session_type=mode,
            question_count=len(rows),
            elapsed_ms=round((monotonic() - started) * 1000),
        )
        return self._paper(practice_id, mode, rows)

    @staticmethod
    def _paper(practice_id: str, mode: str, rows: list) -> dict:
        return {
            "practice_id": practice_id,
            "session_type": mode,
            # 发卷只公开题面。批改使用已落库的完整题目，交卷后回顾再公开答案。
            "questions": [question_payload(row, reveal=False) for row in rows],
            "difficulty_distribution": difficulty_distribution(rows),
        }

    def submit(self, student_id: str, practice_id: str, answers: list[dict]) -> dict:
        with self.repo.submission(student_id, practice_id) as repo:
            return self._submit(repo, student_id, practice_id, answers)

    def _submit(
        self, repo: "PracticeRepository", student_id: str, practice_id: str, answers: list[dict]
    ) -> dict:
        """读取题卷后释放事务，批改成功才加锁提交结果。"""
        with repo.session.begin():
            practice = repo.owned(practice_id, student_id)
            if practice.status == "submitted":
                raise ConflictException("该试卷已提交")
            rows = repo.questions(practice_id)
            questions = [grading_payload(row) for row in rows]
            if (
                not rows
                or len(rows) != practice.question_count
                or any(row.practice_id != practice_id for row in rows)
            ):
                raise InternalErrorException("试卷题目关联异常")
        # 不在数据库事务内等待模型。失败时保留未交卷状态，学生可原卷重试。
        answer_by_id = {item["question_id"]: item.get("answer") for item in answers}
        questions_by_id = {question["question_id"]: question for question in questions}
        if len(answer_by_id) != len(answers) or not answer_by_id.keys() <= questions_by_id.keys():
            raise BadRequestException("作答含重复题目或不属于当前试卷的题目")
        started = monotonic()
        grades = self.grading.grade(questions, answers)
        elapsed_ms = round((monotonic() - started) * 1000)
        by_id = {grade.question_id: grade for grade in grades}
        if len(grades) != len(questions) or by_id.keys() != questions_by_id.keys():
            raise InternalErrorException("批改结果与试卷题目不一致")
        if any(
            not _publishable(grade, questions_by_id[grade.question_id], answer_by_id.get(grade.question_id))
            for grade in grades
        ):
            # 批改器隔离单题故障；交卷在完成批改前保留原卷，不发布临时成绩。
            logger.warning("practice_grading_degraded", practice_id=practice_id, elapsed_ms=elapsed_ms)
            raise GradingDegradedException("部分题目暂未批改成功，成绩未提交，请核对作答后重试")
        with repo.session.begin():
            practice = repo.owned(practice_id, student_id, lock=True)
            if practice.status == "submitted":
                raise ConflictException("该试卷已提交，请到记录中查看结果")
            results = [
                dict(by_id[question_id].model_dump(), explanation=question["explanation"])
                for question_id, question in questions_by_id.items()
            ]
            # 每道题只属于一份试卷且仅提交一次，附加批改明细，不改生成快照和学生原始作答。
            for row in rows:
                if trace := getattr(by_id[row.id], "grading_trace", None):
                    row.content = {**row.content, "_grading_trace": trace}
                if dimensions := getattr(by_id[row.id], "dimension_scores", None):
                    row.content = {**row.content, "_dimension_scores": dimensions}
            repo.store_answers(
                [
                    {
                        "id": new_answer_id(),
                        "practice_id": practice_id,
                        "question_id": question_id,
                        "student_id": student_id,
                        "answer_content": answer_by_id.get(question_id),
                        "is_correct": by_id[question_id].is_correct,
                        "score": by_id[question_id].score,
                        "feedback": by_id[question_id].feedback,
                    }
                    for question_id in questions_by_id
                ]
            )
            practice.total_score = percentage([grade.score for grade in grades], len(questions))
            practice.correct_count = sum(grade.is_correct for grade in grades)
            practice.status = "submitted"
            practice.submitted_at = utcnow()
            result = {
                "practice_id": practice_id,
                "total_score": practice.total_score,
                "full_score": practice.full_score,
                "correct_count": practice.correct_count,
                "question_count": len(questions),
                "results": results,
            }
        logger.info("practice_grading_completed", question_count=len(questions), elapsed_ms=elapsed_ms)
        return result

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
                        "error_code": (
                            "50003"
                            if feedback == DEGRADED_FEEDBACK or feedback.startswith(LEGACY_DEGRADED_PREFIX)
                            else None
                        ),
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
            "difficulty_distribution": difficulty_distribution(questions),
        }
