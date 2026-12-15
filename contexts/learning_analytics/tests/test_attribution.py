"""LLM 归因适配器测试，使用 FakeLLM，不访问网络。"""

from __future__ import annotations

import time
from dataclasses import replace
from time import monotonic

from contexts.learning_analytics.domain.models import TypeStat, WeakPoint
from contexts.learning_analytics.infrastructure.attribution import LLMAttribution
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.llm.fake import FakeLLMAdapter


def point(
    chapter_id: str = "cha-a",
    *,
    recent_accuracy: float | None = None,
) -> WeakPoint:
    """构造一个带兜底文案的薄弱点。"""
    return WeakPoint(
        chapter_id=chapter_id,
        chapter_title="Go 基础",
        accuracy=0.4,
        reason=(
            "章节「Go 基础」正确率 40%（5 题答对 2 题），"
            "其中多选题最弱（40%，5 题对 2 题）。"
            "建议先回看该知识点的课件，再完成 2 道多选题复盘。"
        ),
        answer_count=5,
        recent_accuracy=recent_accuracy,
        recent_count=4 if recent_accuracy is not None else 0,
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


def test_invalid_json_retries_once_before_giving_up() -> None:
    """解析失败必须按 01 文档 §6.2 重试一次，第二次成功则正常返回。"""
    llm = FakeLLMAdapter(
        [
            "这不是 JSON",
            '{"items":[{"chapterId":"cha-a","reason":"多选题先复习变量作用域。"}]}',
        ]
    )

    result = LLMAttribution(llm).attribute([point()])

    assert result == {"cha-a": "多选题先复习变量作用域。"}
    assert llm.call_count == 2


def test_invalid_json_twice_returns_empty_mapping() -> None:
    """两次都解析失败就丢弃该条建议，返回空映射交给应用层兜底。"""
    llm = FakeLLMAdapter(["这不是 JSON", "还是不是 JSON"])

    result = LLMAttribution(llm).attribute([point()])

    assert result == {}
    assert llm.call_count == 2


def test_llm_failure_returns_empty_mapping() -> None:
    """模型服务不可用时不能让整个学情接口失败。"""

    class FailingLLM(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            raise LLMUnavailableException()

    result = LLMAttribution(FailingLLM()).attribute([point()])

    assert result == {}


def test_items_must_be_a_list() -> None:
    """模型把 items 写成字符串时按无效输出处理，不影响看板。"""
    llm = FakeLLMAdapter(['{"items":"不是数组"}'])

    assert LLMAttribution(llm).attribute([point()]) == {}


def test_malformed_items_are_skipped() -> None:
    """非对象条目和非字符串建议被跳过，合法条目仍然生效。"""
    llm = FakeLLMAdapter(
        [
            '{"items":['
            '"bad",'
            '{"chapterId":"cha-a","reason":42},'
            '{"chapterId":"cha-a","reason":"多选题先复习变量作用域。"}'
            "]}"
        ]
    )

    assert LLMAttribution(llm).attribute([point()]) == {
        "cha-a": "多选题先复习变量作用域。"
    }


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


def test_conflicting_percentage_with_type_fact_is_rejected() -> None:
    """引用了题型事实但百分比与统计不符时同样拒绝。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"多选题正确率 80%，先复习变量作用域。"}]}']
    )

    assert LLMAttribution(llm).attribute([point()]) == {}


def test_matching_percentage_is_allowed() -> None:
    """建议中引用与统计一致的正确率时允许正常返回。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"当前正确率 40%，多选题建议复习变量作用域。"}]}']
    )

    result = LLMAttribution(llm).attribute([point()])

    assert result == {"cha-a": "当前正确率 40%，多选题建议复习变量作用域。"}


def test_recent_accuracy_percentage_is_allowed() -> None:
    """提示词给出的最近正确率也是事实，模型可以引用。"""
    llm = FakeLLMAdapter(
        ['{"items":[{"chapterId":"cha-a","reason":"最近 4 题正确率 25%，多选题先复习变量作用域。"}]}']
    )

    result = LLMAttribution(llm).attribute([point(recent_accuracy=0.25)])

    assert result == {"cha-a": "最近 4 题正确率 25%，多选题先复习变量作用域。"}


def test_slow_model_falls_back_within_budget() -> None:
    """模型超过等待预算时立即回落兜底，不拖住整页看板。"""

    class SlowLLM(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            time.sleep(0.4)
            return super().chat(messages, **kwargs)

    adapter = LLMAttribution(SlowLLM(), timeout=0.05)
    started = monotonic()

    result = adapter.attribute([point()])

    assert result == {}
    assert monotonic() - started < 0.3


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


def test_type_facts_use_display_labels_and_preserve_real_counts() -> None:
    weak = replace(point(), type_stats=(
        TypeStat("multi_choice", 2, 4, 2.0, 0.5, 0.5),
        TypeStat("short_answer", 0, 1, 0.5, 0.0, 0.5),
    ))
    for count in ("2/4", "4/4"):
        reason = f"多选题答对{count}，先标注变量作用域，再比较两处返回值。"
        llm = FakeLLMAdapter(['{"items":[{"chapterId":"cha-a","reason":"' + reason + '"}]}'])
        result = LLMAttribution(llm).attribute([weak])
        assert result == ({"cha-a": reason} if count == "2/4" else {})
        assert llm.last_messages
        assert "多选题答对2/4" in llm.last_messages[-1]["content"]
        assert "论述题答对0/1" in llm.last_messages[-1]["content"]


def test_no_points_skips_llm() -> None:
    """没有薄弱点时直接返回，不产生模型调用。"""
    llm = FakeLLMAdapter()

    assert LLMAttribution(llm).attribute([]) == {}
    assert llm.call_count == 0
