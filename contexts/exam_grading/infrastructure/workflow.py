"""批改图只消费题目快照和自然作答。持久化由调用方负责。"""

from collections.abc import Callable
from hashlib import sha256
from typing import TypedDict
from uuid import uuid4

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.func import task
from langgraph.graph import END, START, StateGraph
from pydantic import Field

from contexts.exam_grading.domain.assessment import uses_equal_pair
from contexts.self_practice.domain.ports import GradeResult, TaskLeaseLost
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class AssessedGrade(GradeResult):
    dimension_scores: list[dict] | None = Field(default=None, exclude=True)
    grading_trace: dict | None = Field(default=None, exclude=True)


class GradingState(TypedDict, total=False):
    questions: list[dict]
    answers: list[dict]
    deterministic: list[int]
    subjective: list[int]
    concurrency: int
    submitted: dict
    marks: dict[int, dict]
    results: list[dict]


def _id(question: dict) -> str:
    return question.get("question_id", question.get("questionId", question.get("id", "")))


def _route(state: GradingState) -> dict:
    submitted = {
        item.get("question_id", item.get("questionId")): item.get("answer", item.get("answer_content"))
        for item in state["answers"]
    }
    deterministic, subjective = [], []
    for i, q in enumerate(state["questions"]):
        answer = submitted.get(_id(q))
        kind = q.get("question_type", q.get("questionType"))
        if kind in ("short_answer", "scenario") and isinstance(answer, str) and answer.strip():
            subjective.append(i)
        else:
            deterministic.append(i)
    return dict(deterministic=deterministic, subjective=subjective, submitted=submitted, marks={})


def _snapshot(grade: GradeResult) -> dict:
    return dict(
        grade.model_dump(),
        grading_trace=getattr(grade, "grading_trace", None),
        dimension_scores=getattr(grade, "dimension_scores", None),
    )


def _mark(group: str, grader: Callable, batch: Callable | None = None):
    def node(state: GradingState) -> dict:
        marks = state["marks"].copy()

        def one(i: int, retry_only=False) -> dict:
            question = state["questions"][i]
            question_id = _id(question)
            try:
                grade = grader(
                    question_id,
                    question,
                    state["submitted"].get(question_id),
                    **({"retry_only": True} if retry_only else {}),
                )
            except TaskLeaseLost:
                raise
            except (LLMUnavailableException, TimeoutError, ValueError, KeyError, TypeError) as error:
                logger.warning(
                    "grading_degraded",
                    question_ref=sha256(question_id.encode()).hexdigest()[:16],
                    error_type=type(error).__name__,
                )
                grade = GradeResult(
                    question_id=question_id,
                    score=0,
                    is_correct=False,
                    error_code="50003",
                    feedback="批改未完成，请重新提交",
                )
            return _snapshot(grade)

        def assess_group(indices):
            questions = [state["questions"][i] for i in indices]
            rows = [(_id(q), q, state["submitted"][_id(q)]) for q in questions]
            graded = batch(rows) if batch and len(rows) > 1 else None
            # 完整批次可从检查点恢复，缺项、重号和不合法的单项仅补判一次。
            results = {}
            for i, (qid, _, _) in zip(indices, rows, strict=True):
                if graded is not None and qid in graded:
                    results[i] = _snapshot(graded[qid])
                else:
                    results[i] = one(i, retry_only=graded is not None)
            return results

        indices = state[group]
        if (
            group == "subjective"
            and batch
            and all(uses_equal_pair(state["questions"][i].get("rubric")) for i in indices)
        ):
            size = 3
            indices = indices[: size * state.get("concurrency", 1)]
            assess = task(name="assess_group")(assess_group)
            futures = [assess(indices[i : i + size]) for i in range(0, len(indices), size)]
            for future in futures:
                marks.update(future.result())
        elif group == "subjective":
            # 旧卷量规不统一，沿用逐题并发和单题检查点。
            indices = indices[: state.get("concurrency", 1)]
            assess = task(name="assess_question")(one)
            futures = [(i, assess(i)) for i in indices]
            for index, future in futures:
                marks[index] = future.result()
        else:
            for index in indices:
                marks[index] = one(index)
        return {"marks": marks, group: state[group][len(indices) :]}

    return node


def _collect(state: GradingState) -> dict:
    return {"results": [state["marks"][i] for i in range(len(state["questions"]))]}


class GradingGraph:
    def __init__(
        self,
        objective: Callable,
        subjective: Callable,
        checkpointer: BaseCheckpointSaver | None = None,
        concurrency: int = 3,
        batch: Callable | None = None,
    ):
        self.concurrency = concurrency
        graph = StateGraph(GradingState)
        graph.add_node("route", _route)
        graph.add_node("rules", _mark("deterministic", objective))
        graph.add_node("assess", _mark("subjective", subjective, batch))
        graph.add_node("collect", _collect)
        graph.add_edge(START, "route")
        graph.add_edge("route", "rules")
        for node in ("rules", "assess"):
            graph.add_conditional_edges(
                node, lambda s: "assess" if s["subjective"] else "collect", ["assess", "collect"]
            )
        graph.add_edge("collect", END)
        self.saver = checkpointer if checkpointer is not None else InMemorySaver()
        self.compiled = graph.compile(checkpointer=self.saver, name="GradingGraph")

    def run(
        self, questions: list[dict], answers: list[dict], *, execution_id: str | None = None
    ) -> list[GradeResult]:
        thread_id = f"grading:{execution_id or uuid4().hex}"
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": len(questions) + 5}
        try:
            resume = execution_id is not None and self.saver.get_tuple(config) is not None
            inputs = {"questions": questions, "answers": answers, "concurrency": self.concurrency}
            state = self.compiled.invoke(None if resume else inputs, config, durability="sync")
            return [AssessedGrade.model_validate(item) for item in state["results"]]
        finally:
            if execution_id is None:
                self.saver.delete_thread(thread_id)
