"""答疑用例：检索 -> 过滤 -> LLM 回答 -> 落会话（06 任务卡 §4.2/§4.3）。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.constants import (
    COLLECTION_NAME,
    DEFAULT_SCORE_THRESHOLD,
    DEFAULT_TOP_K,
    EXTRACT_MAX_CHARS,
    EXTRACT_NOTICE,
    FALLBACK_ANSWER,
    FALLBACK_SCORE_THRESHOLD,
    HISTORY_LIMIT,
    HISTORY_ROLES,
)
from contexts.teaching_assistant.domain.errors import ConversationStoreException
from contexts.teaching_assistant.domain.models import AnswerResult, ConversationMessage, SourceRef
from contexts.teaching_assistant.domain.ports import ConversationRepositoryPort
from contexts.teaching_assistant.domain.prompts import build_answer_messages
from contexts.teaching_assistant.domain.query import build_retrieval_query
from shared.common.exception.base import BadRequestException, LLMUnavailableException
from shared.common.util.id_util import new_message_id
from shared.infrastructure.llm.port import LLMPort, request_json
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.port import RetrievalPort

logger = get_logger(__name__)


class AnswerQuestionUseCase:
    """课件答疑用例。"""

    def __init__(
        self,
        *,
        llm: LLMPort,
        retrieval: RetrievalPort,
        repository: ConversationRepositoryPort,
        collection: str = COLLECTION_NAME,
        top_k: int = DEFAULT_TOP_K,
        threshold: float | None = DEFAULT_SCORE_THRESHOLD,
        fallback_threshold: float | None = FALLBACK_SCORE_THRESHOLD,
    ) -> None:
        self._llm = llm
        self._retrieval = retrieval
        self._repository = repository
        self._collection = collection
        self._top_k = max(1, top_k)
        self._threshold = threshold
        self._fallback_threshold = fallback_threshold
        # 本次执行的诊断信息（仅供调试台展示，不进接口契约）
        self.last_reason = "ok"
        self.last_retrieval_query = ""
        self.last_history_count = 0
        self.last_retrieval_pass = "primary"

    def execute(self, *, conversation_id: str, student_id: str, question: str) -> AnswerResult:
        """回答一个问题，并把 user + assistant 两条消息落库。"""
        conversation_id = conversation_id.strip()
        student_id = student_id.strip()
        question = question.strip()
        if not student_id:
            raise BadRequestException("学生 ID 不能为空，游客不能调用答疑接口")
        if not conversation_id:
            raise BadRequestException("会话 ID 不能为空")
        if not question:
            raise BadRequestException("问题不能为空")

        self.last_reason = "ok"
        self.last_retrieval_pass = "primary"
        history = self._load_history(conversation_id, student_id)
        retrieval_query = build_retrieval_query(question, history)
        self.last_retrieval_query = retrieval_query
        self.last_history_count = len(history)
        if retrieval_query != question:
            logger.info(
                "event=teaching_query_rewritten",
                conversation_id=conversation_id,
                student_id=student_id,
            )
        chunks = self._retrieve(retrieval_query)
        if not chunks and self._should_run_second_pass():
            # 一级阈值没命中时，用更低阈值取"候选片段"交给 LLM 裁决是否相关
            chunks = self._retrieve(retrieval_query, threshold=self._fallback_threshold)
            if chunks:
                self.last_retrieval_pass = "fallback"
                logger.info(
                    "event=teaching_retrieval_second_pass",
                    conversation_id=conversation_id,
                    student_id=student_id,
                    candidate_count=len(chunks),
                )

        if not chunks:
            self.last_reason = "no_chunks"
            result = self._fallback()
            self._save_turn(conversation_id, student_id, question, result)
            logger.info(
                "event=teaching_answer_fallback",
                conversation_id=conversation_id,
                student_id=student_id,
                reason="no_chunks",
            )
            return result

        try:
            payload = request_json(
                self._llm,
                build_answer_messages(question, chunks, history),
                temperature=0.1,
                max_tokens=800,
                response_format="json_object",
                required_keys=["answer"],
            )
        except LLMUnavailableException as exc:
            # LLM 挂了不能让整轮失败：退化为课件原文摘录（确定性、可溯源）
            logger.error(
                "event=teaching_llm_unavailable",
                conversation_id=conversation_id,
                student_id=student_id,
                error_type=type(exc).__name__,
            )
            result, reason = self._extractive_result(chunks), "llm_unavailable"
        else:
            if payload is None:
                result, reason = self._extractive_result(chunks), "llm_parse_failed"
            else:
                result, reason = self._build_result(payload, chunks)
        self.last_reason = reason

        if result.answered:
            logger.info(
                "event=teaching_answer",
                conversation_id=conversation_id,
                student_id=student_id,
                source_count=len(result.sources),
            )
        else:
            logger.info(
                "event=teaching_answer_fallback",
                conversation_id=conversation_id,
                student_id=student_id,
                reason=reason,
            )
        self._save_turn(conversation_id, student_id, question, result)
        return result

    def _load_history(self, conversation_id: str, student_id: str) -> list[ConversationMessage]:
        """读取最近对话；读失败时降级为单轮问答，不影响本次回答。"""
        try:
            messages = self._repository.list_recent_messages(
                conversation_id=conversation_id,
                student_id=student_id,
                limit=HISTORY_LIMIT,
            )
        except ConversationStoreException as exc:
            logger.error(
                "event=teaching_history_failed",
                conversation_id=conversation_id,
                student_id=student_id,
                error_type=type(exc).__name__,
            )
            return []
        return [message for message in messages if message.role in HISTORY_ROLES]

    def _should_run_second_pass(self) -> bool:
        """是否需要跑二级（低阈值）检索；未配置或阈值没更低时跳过。"""
        if self._fallback_threshold is None or self._fallback_threshold <= 0:
            return False
        return self._threshold is None or self._fallback_threshold < self._threshold

    def _retrieve(self, question: str, threshold: float | None = None) -> list[SourceRef]:
        effective = self._threshold if threshold is None else threshold
        raw = self._retrieval.search(
            question,
            top_k=self._top_k,
            collection=self._collection,
            threshold=effective,
        )
        chunks: list[SourceRef] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            try:
                score = float(item.get("score") or 0.0)
            except (TypeError, ValueError):
                continue
            if effective is not None and score < effective:
                continue
            metadata = item.get("metadata")
            if not isinstance(metadata, dict):
                metadata = {}
            chunks.append(
                SourceRef(
                    chapter_id=str(metadata.get("chapterId") or ""),
                    title=str(metadata.get("title") or ""),
                    heading_path=str(metadata.get("headingPath") or ""),
                    text=text,
                    score=score,
                )
            )
        return chunks[: self._top_k]

    def _extractive_result(self, chunks: list[SourceRef]) -> AnswerResult:
        """LLM 不可用 / 输出不可解析时的确定性兜底：直接摘录最相关片段原文。"""
        if not chunks:
            return self._fallback()
        best = chunks[0]
        text = best.text.strip()
        if len(text) > EXTRACT_MAX_CHARS:
            text = text[:EXTRACT_MAX_CHARS].rstrip() + "…"
        basis = best.heading_path or best.title or "课件片段"
        return AnswerResult(
            answer=f"{EXTRACT_NOTICE}\n{text}\n（依据：{basis}）",
            sources=[best],
            answered=True,
        )

    def _build_result(self, payload: dict, chunks: list[SourceRef]) -> tuple[AnswerResult, str]:
        answer = payload.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            return self._fallback(), "empty_answer"
        answer = answer.strip()
        if answer == FALLBACK_ANSWER:
            return self._fallback(), "llm_fallback"
        cited = _parse_citations(payload.get("cited"), len(chunks))
        sources = [chunks[index - 1] for index in cited] if cited else list(chunks)
        return AnswerResult(answer=answer, sources=sources, answered=True), "ok"

    @staticmethod
    def _fallback() -> AnswerResult:
        return AnswerResult(answer=FALLBACK_ANSWER, sources=[], answered=False)

    def _save_turn(
        self,
        conversation_id: str,
        student_id: str,
        question: str,
        result: AnswerResult,
    ) -> None:
        user_message = ConversationMessage(
            message_id=new_message_id(),
            conversation_id=conversation_id,
            user_id=student_id,
            role="user",
            message=question,
            sources=None,
        )
        assistant_message = ConversationMessage(
            message_id=new_message_id(),
            conversation_id=conversation_id,
            user_id=student_id,
            role="assistant",
            message=result.answer,
            sources=[source.to_payload() for source in result.sources],
        )
        try:
            self._repository.save_messages([user_message, assistant_message])
        except ConversationStoreException as exc:
            # 落库失败不能把已经花过 token 的答案丢掉：只记事件，答案照常返回
            logger.error(
                "event=teaching_persist_failed",
                conversation_id=conversation_id,
                student_id=student_id,
                answered=result.answered,
                source_count=len(result.sources),
                error_type=type(exc).__name__,
            )


def _parse_citations(value: object, max_index: int) -> list[int]:
    """解析 LLM 返回的 1-based 引用编号，过滤越界与重复。"""
    if not isinstance(value, list):
        return []
    result: list[int] = []
    for item in value:
        try:
            index = int(item)
        except (TypeError, ValueError):
            continue
        if 1 <= index <= max_index and index not in result:
            result.append(index)
    return result
