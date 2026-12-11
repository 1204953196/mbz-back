"""答疑用例单测：注入 Fake LLM / Fake 检索 / 内存仓库。"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from contexts.teaching_assistant.application.ask import AnswerQuestionUseCase
from contexts.teaching_assistant.domain.constants import FALLBACK_ANSWER, HISTORY_LIMIT
from contexts.teaching_assistant.domain.errors import ConversationStoreException
from contexts.teaching_assistant.domain.models import ConversationMessage, ConversationSummary
from contexts.teaching_assistant.domain.ports import ConversationRepositoryPort
from shared.common.exception.base import BadRequestException
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.retrieval.port import RetrievalPort


class FakeRetrieval:
    """可编程检索替身。"""

    def __init__(self, results: list[dict]) -> None:
        self.results = results
        self.calls: list[dict] = []

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        self.calls.append(
            {"query": query, "top_k": top_k, "collection": collection, "threshold": threshold}
        )
        return list(self.results)


class InMemoryConversationRepository:
    """内存仓库替身；可模拟读写失败。"""

    def __init__(self, *, fail_on_write: bool = False, fail_on_read: bool = False) -> None:
        self.messages: list[ConversationMessage] = []
        self.fail_on_write = fail_on_write
        self.fail_on_read = fail_on_read

    def save_messages(self, messages: list[ConversationMessage]) -> None:
        if self.fail_on_write:
            raise ConversationStoreException("模拟写失败")
        self.messages.extend(messages)

    def list_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        rows = [
            message
            for message in self.messages
            if message.conversation_id == conversation_id and message.user_id == student_id
        ]
        return rows[(page - 1) * page_size : page * page_size], len(rows)

    def list_recent_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        limit: int = 6,
    ) -> list[ConversationMessage]:
        if self.fail_on_read:
            raise ConversationStoreException("模拟读失败")
        rows = [
            message
            for message in self.messages
            if message.conversation_id == conversation_id and message.user_id == student_id
        ]
        return rows[-max(1, limit) :]

    def list_conversations(
        self,
        *,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        rows = [
            ConversationSummary(
                conversation_id=message.conversation_id,
                student_id=message.user_id,
                message_count=1,
                started_at=message.created_at or datetime.now(UTC),
                last_message_at=message.created_at or datetime.now(UTC),
            )
            for message in self.messages
            if message.user_id == student_id
        ]
        return rows[(page - 1) * page_size : page * page_size], len(rows)


def _chunk(
    text: str,
    *,
    chapter_id: str = "cha_1",
    title: str = "并发",
    heading: str = "第2章 > goroutine",
) -> dict:
    return {
        "text": text,
        "score": 0.82,
        "metadata": {"chapterId": chapter_id, "title": title, "headingPath": heading},
    }


def _use_case(
    *,
    results: list[dict],
    responses: list[str],
    repository: InMemoryConversationRepository | None = None,
) -> tuple[AnswerQuestionUseCase, FakeLLMAdapter, FakeRetrieval, InMemoryConversationRepository]:
    llm = FakeLLMAdapter(responses=responses)
    retrieval = FakeRetrieval(results)
    repository = repository or InMemoryConversationRepository()
    use_case = AnswerQuestionUseCase(llm=llm, retrieval=retrieval, repository=repository)
    return use_case, llm, retrieval, repository


def test_fake_implementations_match_ports():
    assert isinstance(FakeRetrieval([]), RetrievalPort)
    assert isinstance(InMemoryConversationRepository(), ConversationRepositoryPort)


def test_no_chunks_returns_fixed_fallback_and_persists_two_messages():
    use_case, llm, _, repository = _use_case(results=[], responses=[])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="什么是闭包？")
    assert result.answered is False
    assert result.answer == FALLBACK_ANSWER
    assert result.sources == []
    assert llm.call_count == 0
    assert len(repository.messages) == 2
    assert repository.messages[0].role == "user"
    assert repository.messages[0].sources is None
    assert repository.messages[1].role == "assistant"
    assert repository.messages[1].sources == []


def test_answer_with_citation_returns_source_and_persists():
    results = [
        _chunk("goroutine 是 Go 的轻量级并发单元。", chapter_id="cha_1", heading="第2章 > goroutine"),
        _chunk("channel 用于 goroutine 间通信。", chapter_id="cha_2", heading="第2章 > channel"),
    ]
    response = json.dumps({"answer": "goroutine 是轻量级并发单元。", "cited": [1]}, ensure_ascii=False)
    use_case, llm, retrieval, repository = _use_case(results=results, responses=[response])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="goroutine 是什么？")
    assert result.answered is True
    assert result.answer == "goroutine 是轻量级并发单元。"
    assert len(result.sources) == 1
    assert result.sources[0].chapter_id == "cha_1"
    assert result.sources[0].heading_path == "第2章 > goroutine"
    assert llm.call_count == 1
    assert retrieval.calls[0]["collection"] == "teaching_assistant_chunks"
    assert len(repository.messages) == 2
    assert repository.messages[1].sources[0]["chapterId"] == "cha_1"
    assert repository.messages[1].sources[0]["headingPath"] == "第2章 > goroutine"


def test_invalid_llm_output_falls_back_after_retry():
    results = [_chunk("闭包是函数和其词法环境的组合。")]
    use_case, llm, _, repository = _use_case(results=results, responses=["not json", "still not json"])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="什么是闭包？")
    assert result.answered is False
    assert result.answer == FALLBACK_ANSWER
    assert result.sources == []
    assert llm.call_count == 2
    assert len(repository.messages) == 2


def test_empty_student_id_rejected():
    use_case, _, _, _ = _use_case(results=[], responses=[])
    with pytest.raises(BadRequestException):
        use_case.execute(conversation_id="conv_1", student_id="   ", question="问题")


def test_empty_question_rejected():
    use_case, _, _, _ = _use_case(results=[], responses=[])
    with pytest.raises(BadRequestException):
        use_case.execute(conversation_id="conv_1", student_id="stu_1", question="   ")


def test_empty_conversation_id_rejected():
    use_case, _, _, _ = _use_case(results=[], responses=[])
    with pytest.raises(BadRequestException):
        use_case.execute(conversation_id="   ", student_id="stu_1", question="问题")


def test_invalid_citation_falls_back_to_all_chunks():
    results = [_chunk("片段一"), _chunk("片段二", chapter_id="cha_2")]
    response = json.dumps({"answer": "综合回答", "cited": [99]}, ensure_ascii=False)
    use_case, _, _, _ = _use_case(results=results, responses=[response])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is True
    assert len(result.sources) == 2


def test_empty_answer_falls_back():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "   ", "cited": [1]}, ensure_ascii=False)
    use_case, _, _, _ = _use_case(results=results, responses=[response])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is False
    assert result.answer == FALLBACK_ANSWER


def test_llm_fallback_phrase_is_treated_as_no_answer():
    results = [_chunk("片段")]
    response = json.dumps({"answer": FALLBACK_ANSWER, "cited": []}, ensure_ascii=False)
    use_case, _, _, _ = _use_case(results=results, responses=[response])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is False
    assert result.sources == []


def test_threshold_filters_low_score_results_even_if_retrieval_ignores_it():
    results = [
        {
            "text": "低分片段",
            "score": 0.1,
            "metadata": {"chapterId": "cha_1", "title": "t", "headingPath": "h"},
        }
    ]
    use_case, llm, _, _ = _use_case(results=results, responses=[])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is False
    assert llm.call_count == 0


def test_invalid_retrieval_items_are_skipped():
    results = [
        "not a dict",
        {"text": "   ", "score": 0.9},
        {"text": "坏分数", "score": "bad", "metadata": "not dict"},
        _chunk("有效片段", chapter_id="cha_ok"),
    ]
    response = json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)
    use_case, _, _, _ = _use_case(results=results, responses=[response])
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is True
    assert len(result.sources) == 1
    assert result.sources[0].chapter_id == "cha_ok"


def test_retrieval_called_with_top_k_and_threshold():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)
    use_case, _, retrieval, _ = _use_case(results=results, responses=[response])
    use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert retrieval.calls[0]["top_k"] == 5
    assert retrieval.calls[0]["threshold"] == 0.35


def _history_message(role: str, text: str, *, index: int = 0) -> ConversationMessage:
    return ConversationMessage(
        message_id=f"msg_{role}_{index}",
        conversation_id="conv_1",
        user_id="stu_1",
        role=role,
        message=text,
        sources=[] if role == "assistant" else None,
    )


def test_recent_history_is_injected_into_prompt():
    results = [_chunk("goroutine 是 Go 的轻量级并发单元。")]
    response = json.dumps({"answer": "它更轻量。", "cited": [1]}, ensure_ascii=False)
    use_case, llm, _, repository = _use_case(results=results, responses=[response])
    repository.messages.extend(
        [
            _history_message("user", "goroutine 是什么？", index=1),
            _history_message("assistant", "是轻量级并发单元。", index=2),
        ]
    )
    use_case.execute(conversation_id="conv_1", student_id="stu_1", question="它有什么缺点？")
    user_content = llm.last_messages[-1]["content"]
    assert "最近对话" in user_content
    assert "学员：goroutine 是什么？" in user_content
    assert "助教：是轻量级并发单元。" in user_content
    # 历史必须排在课件片段之前，且仍以本次问题结尾
    assert user_content.index("最近对话") < user_content.index("课件片段")
    assert user_content.endswith("它有什么缺点？")


def test_history_is_limited_to_latest_turns():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)
    use_case, llm, _, repository = _use_case(results=results, responses=[response])
    repository.messages.extend(
        [_history_message("user", f"历史{index}", index=index) for index in range(HISTORY_LIMIT + 4)]
    )
    use_case.execute(conversation_id="conv_1", student_id="stu_1", question="当前问题")
    user_content = llm.last_messages[-1]["content"]
    assert "历史0" not in user_content
    assert f"历史{HISTORY_LIMIT + 4 - 1}" in user_content


def test_follow_up_question_uses_previous_question_for_retrieval():
    results = [_chunk("LangGraph 是构建多步骤 Agent 的框架。")]
    response = json.dumps({"answer": "优点是可控。", "cited": [1]}, ensure_ascii=False)
    use_case, llm, retrieval, repository = _use_case(results=results, responses=[response])
    repository.messages.extend(
        [
            _history_message("user", "LangGraph 是什么？", index=1),
            _history_message("assistant", "是构建多步骤 Agent 的框架。", index=2),
        ]
    )
    use_case.execute(conversation_id="conv_1", student_id="stu_1", question="它有什么优点？")
    assert retrieval.calls[0]["query"] == "LangGraph 是什么？ 它有什么优点？"
    assert "它有什么优点？" in llm.last_messages[-1]["content"]


def test_standalone_question_is_not_rewritten():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)
    use_case, _, retrieval, repository = _use_case(results=results, responses=[response])
    repository.messages.extend([_history_message("user", "上一个问题", index=1)])
    use_case.execute(conversation_id="conv_1", student_id="stu_1", question="MCP 是什么？")
    assert retrieval.calls[0]["query"] == "MCP 是什么？"


def test_history_read_failure_degrades_to_single_turn():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)
    repository = InMemoryConversationRepository(fail_on_read=True)
    use_case, llm, _, _ = _use_case(results=results, responses=[response], repository=repository)
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is True
    assert "最近对话" not in llm.last_messages[-1]["content"]


def test_persist_failure_does_not_lose_answer():
    results = [_chunk("片段")]
    response = json.dumps({"answer": "已经生成的答案。", "cited": [1]}, ensure_ascii=False)
    repository = InMemoryConversationRepository(fail_on_write=True)
    use_case, _, _, _ = _use_case(results=results, responses=[response], repository=repository)
    result = use_case.execute(conversation_id="conv_1", student_id="stu_1", question="问题")
    assert result.answered is True
    assert result.answer == "已经生成的答案。"
    assert repository.messages == []
