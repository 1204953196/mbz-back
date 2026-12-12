"""LLM 归因适配器测试，使用 FakeLLM，不访问网络。"""

from __future__ import annotations

from contexts.learning_analytics.domain.models import WeakPoint
from contexts.learning_analytics.infrastructure.attribution import LLMAttribution
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.llm.fake import FakeLLMAdapter


def point(chapter_id: str = "cha-a") -> WeakPoint:
    """构造一个带兜底文案的薄弱点。"""
    return WeakPoint(
        chapter_id=chapter_id,
        chapter_title="Go 基础",
        accuracy=0.4,
        reason="章节「Go 基础」正确率 40%，建议回看对应视频并加强练习",
        answer_count=5,
        topics=("变量作用域", "函数返回值"),
    )


def test_valid_json_returns_reason_by_chapter() -> None:
    """合法 JSON 应按 chapterId 返回清洗后的一句话建议。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"多选题先复习变量作用域，再完成两道同类题。"}]}']
    )

    result = LLMAttribution(llm).attribute([point()])

    assert result == {"cha-a": "多选题先复习变量作用域，再完成两道同类题。"}
    assert llm.call_count == 1


def test_cached_reason_skips_second_llm_call() -> None:
    """完全相同的章节统计再次请求时应直接使用缓存。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"多选题先复习变量作用域，再完成两道同类题。"}]}']
    )
    adapter = LLMAttribution(llm)

    first = adapter.attribute([point()])
    second = adapter.attribute([point()])

    assert first == second == {
        "cha-a": "多选题先复习变量作用域，再完成两道同类题。"
    }
    assert llm.call_count == 1


def test_invalid_json_does_not_retry() -> None:
    """输出不是 JSON 时只调用一次，并返回空映射交给应用层兜底。"""
    llm = FakeLLMAdapter(["这不是 JSON"])

    result = LLMAttribution(llm).attribute([point()])

    assert result == {}
    assert llm.call_count == 1


def test_llm_failure_returns_empty_mapping() -> None:
    """模型服务不可用时不能让整个学情接口失败。"""

    class FailingLLM(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            raise LLMUnavailableException()

    result = LLMAttribution(FailingLLM()).attribute([point()])

    assert result == {}


def test_unknown_chapter_and_blank_reason_are_ignored() -> None:
    """模型返回的未知章节和空白建议不能污染领域结果。"""
    llm = FakeLLMAdapter(
        [
            '{"items":['
            '{"chapterId":"cha-other","reason":"无关建议"},'
            '{"chapterId":"cha-a","reason":"   "}'
            "]}"
        ]
    )

    assert LLMAttribution(llm).attribute([point()]) == {}


def test_conflicting_percentage_is_rejected() -> None:
    """模型不能把真实的 40% 改写成其他百分比。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"正确率已达 80%，建议继续。"}]}']
    )

    assert LLMAttribution(llm).attribute([point()]) == {}


def test_matching_percentage_is_allowed() -> None:
    """建议中引用与统计一致的正确率时允许正常返回。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"当前正确率 40%，多选题建议复习变量作用域。"}]}']
    )

    result = LLMAttribution(llm).attribute([point()])

    assert result == {"cha-a": "当前正确率 40%，多选题建议复习变量作用域。"}


def test_prompt_contains_course_specific_topics() -> None:
    """LLM 提示词必须包含错题主题，才能生成课程相关内容。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"多选题先复习变量作用域，再完成两道同类题。"}]}']
    )

    LLMAttribution(llm).attribute([point()])

    assert llm.last_messages is not None
    prompt = llm.last_messages[-1]["content"]
    assert "变量作用域" in prompt
    assert "函数返回值" in prompt


def test_no_points_skips_llm() -> None:
    """没有薄弱点时直接返回，不产生模型调用。"""
    llm = FakeLLMAdapter()

    assert LLMAttribution(llm).attribute([]) == {}
    assert llm.call_count == 0
