"""按题型配额生成试卷。不绑定试卷题位，难度只记录实际分布。"""

import os
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil
from time import monotonic
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.func import task
from langgraph.graph import END, START, StateGraph
from pydantic import Field

from contexts.exam_paper_generation.domain.blueprint import (
    ability_levels,
    coverage,
    question_key,
    rephrased_choice,
    stem_key,
)
from contexts.exam_paper_generation.domain.context import Budget, public_material, windows
from contexts.exam_paper_generation.domain.material import clean, code_blank
from contexts.self_practice.domain.ports import Question, QuestionPlan
from shared.common.exception.base import (
    ContentMissingException,
    LLMInvalidOutputException,
    LLMUnavailableException,
)
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


def _batch_limit() -> int:
    try:
        return max(1, min(10, int(os.getenv("MBZ_BATCH_MAX_QUESTIONS", "3"))))
    except ValueError:
        return 3


MAX_BATCH_QUESTIONS = _batch_limit()
MAX_CONCURRENT_BATCHES = 4
KIND_ORDER = ("multi_choice", "short_answer", "scenario", "code_fill")


@dataclass(frozen=True)
class QuestionBatch:
    """一次生成请求：题型、数量、材料和难度建议。没有试卷题位。"""

    kind: str
    count: int
    video_id: str = ""
    body: str = ""
    blank: tuple[str, str] | None = None
    rows: list[dict] | None = None
    difficulty: dict[str, int] | None = None
    code_ref: dict | None = None
    budget: dict | None = None
    window_part: tuple[int, int] = (0, 1)

    @property
    def material(self):
        return public_material(self.rows) if self.rows else self.body


class GeneratedQuestion(Question):
    """对外隐藏评分标准和内部审核字段。"""

    rubric: list[dict] | None = Field(default=None, exclude=True)
    teaching: dict = Field(default_factory=dict, exclude=True)


BatchResult = tuple[list[Question], dict]
BatchSnapshot = tuple[list[dict], dict]


def _snapshot(candidate: BatchResult) -> BatchSnapshot:
    questions, stats = candidate
    records = [
        dict(q.model_dump(), rubric=getattr(q, "rubric", None), teaching=getattr(q, "teaching", {}))
        for q in questions
    ]
    return records, stats


def _parallel(
    work: Callable, batches: list[dict], limit: int = MAX_CONCURRENT_BATCHES
) -> list[BatchSnapshot]:
    futures = []
    active = set()
    for index in range(len(batches)):
        if len(active) >= limit:
            done, active = wait(active, return_when=FIRST_COMPLETED)
            for completed in done:
                completed.result()
        future = work(index)
        futures.append(future)
        active.add(future)
    return [future.result() for future in futures]


class GenerationState(TypedDict, total=False):
    videos: Sequence[dict]
    material: list[tuple[str, str]]
    execution_id: str
    generation_version: int
    plan: dict
    difficulty: dict[str, dict[str, int]]
    code_planned: bool
    pending: list[dict]
    expected: int
    candidates: list[BatchSnapshot]
    accepted: list[dict]
    failures: dict[str, int]
    attempt: int
    concurrency: int
    budget: dict
    exam: bool
    final_questions: list[dict]


class PracticeGenerationState(GenerationState, total=False):
    content: str


class ExamGenerationState(GenerationState, total=False):
    merged_summary: str


def _documents(state: PracticeGenerationState) -> dict:
    material = []
    for video in state["videos"]:
        document = video.get("courseDocument") or (state["content"] if len(state["videos"]) == 1 else "")
        body = clean(document)
        if not body or not video.get("videoId"):
            logger.warning("video_failed", reason="missing_per_source_document")
            return {"material": []}
        material.append((video["videoId"], body))
    return {"material": material}


def _summaries(state: ExamGenerationState) -> dict:
    material = []
    for video in state["videos"]:
        summary = clean(video.get("summary") or "")
        if summary and video.get("videoId"):
            title = clean(video.get("title") or "")
            material.append((video["videoId"], f"{title}\n{summary}".strip()))
    if not material:
        raise ContentMissingException("该章节暂无可考内容")
    return {
        "material": material,
        "exam": True,
        "merged_summary": "\n\n".join(body for _, body in material),
        "plan": QuestionPlan(multi_choice=20, short_answer=5, scenario=1, code_fill=1).model_dump(),
    }


def _difficulty(plan: QuestionPlan) -> dict[str, dict[str, int]]:
    """按题型给出建议难度分布，只作为出题提示和前端展示口径。"""
    levels = ability_levels(plan.multi_choice, plan.short_answer, plan.scenario)
    parts = {
        "multi_choice": levels[: plan.multi_choice],
        "short_answer": levels[plan.multi_choice : plan.multi_choice + plan.short_answer],
        "scenario": levels[plan.multi_choice + plan.short_answer :],
    }
    return {kind: dict(Counter(levels_part)) for kind, levels_part in parts.items() if levels_part}


def _split(count: int, capacity: int) -> list[int]:
    if count <= 0:
        return []
    size = ceil(count / ceil(count / capacity))
    return [min(size, count - start) for start in range(0, count, size)]


def _batches(state: GenerationState) -> dict:
    plan = QuestionPlan.model_validate(state["plan"])
    budget = Budget(**state["budget"])
    title_lengths = (
        {v["videoId"]: len(clean(v.get("title") or "")) for v in state["videos"] if v.get("videoId")}
        if state["exam"]
        else {}
    )
    groups = windows(state["material"], state["exam"], budget, title_lengths)
    if state["material"] and not groups:
        raise ContentMissingException("素材缺少可用于非代码题的文字讲解")
    difficulty = _difficulty(plan)
    pending: list[dict] = []
    expected = 0
    for kind in ("multi_choice", "short_answer", "scenario"):
        count = getattr(plan, kind)
        if not count:
            continue
        if not groups:
            raise ContentMissingException("素材缺少可用于非代码题的文字讲解")
        # 题型配额按窗口轮转分配；每个请求只带数量，不绑定试卷题位。
        base, extra = divmod(count, len(groups))
        for index, rows in enumerate(groups):
            window_count = base + (1 if index < extra else 0)
            if not window_count:
                continue
            capacity = min(budget.capacity(kind, public_material(rows)), MAX_BATCH_QUESTIONS)
            sizes = _split(window_count, capacity)
            for part, size in enumerate(sizes):
                pending.append(
                    asdict(
                        QuestionBatch(
                            kind,
                            size,
                            rows=rows,
                            difficulty=difficulty.get(kind),
                            budget=state["budget"],
                            window_part=(part, len(sizes)),
                        )
                    )
                )
            expected += window_count
    code_planned = False
    if plan.code_fill:
        for video_id, body in state["material"]:
            if blank := code_blank(body):
                budget.capacity("code_fill", [blank[0].replace("___(1)___", blank[1]), blank[0]])
                original = blank[0].replace("___(1)___", blank[1])
                start = body.index(original)
                pending.append(
                    asdict(
                        QuestionBatch(
                            "code_fill",
                            1,
                            video_id,
                            blank[0],
                            blank,
                            code_ref=dict(
                                id=f"{video_id}-CODE",
                                video_id=video_id,
                                source_type="title_summary" if state["exam"] else "courseDocument",
                                source_sha256=sha256(body.encode()).hexdigest(),
                                start=start,
                                end=start + len(original),
                                evidence=original,
                            ),
                            difficulty={"应用": 1},
                            budget=state["budget"],
                        )
                    )
                )
                code_planned = True
                expected += 1
                break
    return {
        "pending": pending,
        "expected": expected,
        "difficulty": difficulty,
        "code_planned": code_planned,
        "accepted": [],
        "attempt": 0,
    }


def _merge(state: GenerationState) -> dict:
    accepted = list(state.get("accepted", []))
    seen = {question_key(q) for q in accepted}
    seen_stems = {stem_key(q) for q in accepted}
    failures: Counter[str] = Counter(state.get("failures", {}))
    pending = []
    batches = []
    # 只补原批次的缺额，沿用该批素材和代码出处。本卷内按完整题面和答案去重。
    for batch, (questions, stats) in zip(state["pending"], state["candidates"], strict=True):
        if isinstance(stats, set):  # 旧检查点只记录去重后的错误类型
            stats = {"legacy_reasons": sorted(stats)}
        failures.update(stats.get("legacy_reasons", []))
        remaining = batch["count"]
        dropped = Counter()
        for question in questions:
            if not question["stem"].strip() or question["question_type"] != batch["kind"]:
                dropped["invalid_question"] += 1
                continue
            key = question_key(question)
            stem = stem_key(question)
            if key in seen or stem in seen_stems or rephrased_choice(question, accepted):
                dropped["duplicate"] += 1
            elif not remaining:
                dropped["over_limit"] += 1
            else:
                seen.add(key)
                seen_stems.add(stem)
                accepted.append(question)
                remaining -= 1
        if remaining:
            pending.append({**batch, "count": remaining})
        if stats.get("error"):
            failures[stats["error"]] += 1
        elif "returned" in stats:
            short = max(0, batch["count"] - stats["returned"])
            stats = {**stats, "underproduced": short}
            if short:
                failures["underproduced"] += short
        failures.update(stats.get("validation_rejected", {}))
        failures.update(stats.get("review_rejected", {}))
        failures.update(dropped)
        batches.append(
            dict(
                kind=batch["kind"],
                requested=batch["count"],
                **stats,
                after_review=len(questions),
                merge_rejected=dict(dropped),
                added=batch["count"] - remaining,
                missing=remaining,
            )
        )
    counts = Counter(question["question_type"] for question in accepted)
    logger.info(
        "paper_round",
        task_id=state.get("execution_id"),
        batches=batches,
        round_number=state["attempt"] + 1,
        planned=state["expected"],
        accepted=len(accepted),
        by_kind=dict(counts),
        failures=dict(failures),
        pending=[dict(kind=b["kind"], count=b["count"]) for b in pending],
        observed_levels=dict(Counter((q.get("teaching") or {}).get("observed", "未知") for q in accepted)),
    )
    return {
        "accepted": accepted,
        "pending": pending,
        "attempt": state["attempt"] + 1,
        "candidates": [],
        "failures": dict(failures),
    }


def _finish(state: GenerationState) -> dict:
    failures = state.get("failures", {})
    if failures.get("model_unavailable") and not state.get("accepted"):
        raise LLMUnavailableException("模型暂不可用，未占用出题次数，请稍后重试")
    if failures.get("review_unavailable") and state["exam"] and not state.get("accepted"):
        raise LLMUnavailableException("考试审核服务暂不可用，未发卷且未占用次数，请重试")
    plan = QuestionPlan.model_validate(state["plan"])
    questions = list(state.get("accepted", []))
    counts = Counter(question["question_type"] for question in questions)
    planned = {kind: getattr(plan, kind) for kind in KIND_ORDER}
    if not state.get("code_planned"):
        planned["code_fill"] = 0
    missing = sum(max(0, planned[kind] - counts[kind]) for kind in KIND_ORDER)
    # 题量只用于计划、限量和补题。非空试卷按实际题目发放和计分。
    if not questions:
        raise LLMInvalidOutputException("没有可发放的题目，未占用次数")

    def complete(question: dict) -> bool:
        teaching = question.get("teaching") or {}
        base = bool(teaching.get("evidence_verified") and teaching.get("source_refs"))
        if not state["exam"]:
            return base
        return base and not question.get("review_degraded") and bool(teaching.get("semantic_verified"))

    verified = [question for question in questions if complete(question)]
    degraded = [question for question in questions if not complete(question)]
    # 考试审核整体不可用且没有任何通过语义核题的题目时仍然回滚重试；
    # 单题缺少来源/证据时不再整卷失败，改为带降级标记发卷。
    if state["exam"] and failures.get("review_unavailable") and not verified:
        raise LLMUnavailableException("考试审核服务暂不可用，未发卷且未占用次数，请重试")
    for question in degraded:
        question["review_degraded"] = True
    questions = verified + degraded
    counts = Counter(question["question_type"] for question in questions)
    questions.sort(key=lambda q: (KIND_ORDER.index(q["question_type"]), q["stem"]))
    distribution = dict(Counter((q.get("teaching") or {}).get("observed", "未知") for q in questions))
    logger.info(
        "paper_acceptance",
        planned=planned,
        actual=dict(counts),
        missing=missing,
        verified=len(verified),
        degraded=len(degraded),
        difficulty=distribution,
        exam=state["exam"],
    )
    logger.info("paper_coverage", **coverage(questions, state["material"]))
    return {"final_questions": questions}


class GenerationGraph:
    """练习和考试共用按题型配额的工作流；任务内步骤仍由检查点恢复。"""

    def __init__(
        self, ask: Callable, review: Callable, retries: int, checkpointer: BaseCheckpointSaver | None = None
    ):
        graph = StateGraph(self.schema)
        graph.add_node(self.entry, self.prepare)
        graph.add_node("allocate", _batches, input_schema=self.schema)

        def run_stage(state, work, stage):
            started = monotonic()
            limit = state.get("concurrency", MAX_CONCURRENT_BATCHES)
            result = _parallel(work, state["pending"], limit)
            logger.info(
                "paper_stage",
                stage=stage,
                round_number=state["attempt"] + 1,
                concurrency=limit,
                batches=len(result),
                elapsed_ms=round((monotonic() - started) * 1000),
            )
            return {"candidates": result}

        def generate(state: GenerationState) -> dict:
            exclusions = tuple(q["stem"] for q in state.get("accepted", []))

            @task
            def generate_batch(index: int) -> BatchSnapshot:
                try:
                    return _snapshot(ask(QuestionBatch(**state["pending"][index]), exclusions))
                except LLMUnavailableException:
                    return [], {"error": "model_unavailable"}

            return run_stage(state, generate_batch, "generate")

        def audit(state: GenerationState) -> dict:
            @task
            def review_batch(index: int) -> BatchSnapshot:
                batch = QuestionBatch(**state["pending"][index])
                records, stats = state["candidates"][index]
                if isinstance(stats, set):
                    stats = {"legacy_reasons": sorted(stats)}
                questions = [GeneratedQuestion.model_validate(record) for record in records]
                accepted = _snapshot(review(batch, (questions, stats), state["exam"]))
                return accepted

            return run_stage(state, review_batch, "review")

        graph.add_node("generate", generate)
        graph.add_node("review", audit, input_schema=self.schema)
        graph.add_node("merge", _merge)
        graph.add_node("finish", _finish, input_schema=self.schema)
        graph.add_edge(START, self.entry)
        graph.add_edge(self.entry, "allocate")
        graph.add_edge("allocate", "generate")
        graph.add_edge("generate", "review")
        graph.add_edge("review", "merge")
        graph.add_conditional_edges(
            "merge",
            lambda s: "retry" if s["pending"] and s["attempt"] <= retries else "done",
            {"retry": "generate", "done": "finish"},
        )
        graph.add_edge("finish", END)
        self.saver = checkpointer if checkpointer is not None else InMemorySaver()
        self.compiled = graph.compile(checkpointer=self.saver, name=type(self).__name__)

    def run(self, *, execution_id: str | None = None, **inputs) -> list[Question]:
        videos = inputs["videos"]
        chapters = {v.get("chapterId") for v in videos}
        if len(chapters) > 1 or len({v.get("videoId") for v in videos}) != len(videos):
            raise ContentMissingException("出题素材跨章或存在重复来源")
        inputs["generation_version"] = 3
        inputs["execution_id"] = execution_id or uuid4().hex
        inputs["budget"] = asdict(Budget.configured())
        thread_id = f"{self.kind}:{inputs['execution_id']}"
        config = {"configurable": {"thread_id": thread_id}}
        try:
            checkpoint = self.saver.get_tuple(config) if execution_id is not None else None
            resume = checkpoint is not None
            if checkpoint is not None:
                channels = checkpoint.checkpoint["channel_values"]
                # 首个检查点只保存原始输入，尚未分配批次和难度。
                initial = channels.get("__start__", {})
                if channels.get("generation_version", initial.get("generation_version")) not in (2, 3):
                    raise LLMInvalidOutputException("旧版出题任务无法恢复，请重新生成")
            state = self.compiled.invoke(None if resume else inputs, config, durability="sync")
            return [GeneratedQuestion.model_validate(q) for q in state["final_questions"]]
        finally:
            if execution_id is None:
                self.saver.delete_thread(thread_id)


class PracticeGenerationGraph(GenerationGraph):
    kind = "generation"
    schema = PracticeGenerationState
    entry = "practice_documents"
    prepare = staticmethod(_documents)


class ChapterExamGenerationGraph(GenerationGraph):
    kind = "exam"
    schema = ExamGenerationState
    entry = "exam_summaries"
    prepare = staticmethod(_summaries)
