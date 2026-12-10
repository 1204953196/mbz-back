"""答疑用例：检索 -> 过滤 -> LLM 回答 -> 落会话（06 任务卡 §4.2/§4.3）。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.constants import (
    COLLECTION_NAME,
    DEFAULT_SCORE_THRESHOLD,
    DEFAULT_TOP_K,
    FALLBACK_ANSWER,
)
from contexts.teaching_assistant.domain.models import AnswerResult, ConversationMessage, SourceRef
from contexts.teaching_assistant.domain.ports import ConversationRepositoryPort
from contexts.teaching_assistant.domain.prompts import build_answer_messages
from shared.common.exception.base import BadRequestException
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
    ) -> None:
        self._llm = llm
        self._retrieval = retrieval
        self._repository = repository
        self._collection = collection
        self._top_k = max(1, top_k)
        self._threshold = threshold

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

        chunks = self._retrieve(question)
        if not chunks:
            result = self._fallback()
            self._save_turn(conversation_id, student_id, question, result)
            logger.info(
                "event=teaching_answer_fallback",
                conversation_id=conversation_id,
                student_id=student_id,
                reason="no_chunks",
            )
            return result

        payload = request_json(
            self._llm,
            build_answer_messages(question, chunks),
            temperature=0.1,
            max_tokens=800,
            response_format="json_object",
            required_keys=["answer"],
        )
        if payload is None:
            result, reason = self._fallback(), "llm_parse_failed"
        else:
            result, reason = self._build_result(payload, chunks)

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

    def _retrieve(self, question: str) -> list[SourceRef]:
        raw = self._retrieval.search(
            question,
            top_k=self._top_k,
            collection=self._collection,
            threshold=self._threshold,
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
            if self._threshold is not None and score < self._threshold:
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
        self._repository.save_messages([user_message, assistant_message])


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
