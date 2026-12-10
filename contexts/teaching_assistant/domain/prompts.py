"""答疑 prompt 模板（06 任务卡 §4.2）。

application 层禁止拼 prompt，模板集中在这里；只允许基于给定片段回答。
"""

from __future__ import annotations

from contexts.teaching_assistant.domain.constants import FALLBACK_ANSWER
from contexts.teaching_assistant.domain.models import SourceRef

_SYSTEM_PROMPT = (
    "你是课程答疑助教。只能依据下面给出的课件片段回答，"
    "禁止使用片段之外的知识，禁止编造。"
    "如果片段不足以回答，请把 answer 设为固定话术："
    f"“{FALLBACK_ANSWER}”，cited 设为 []。"
    '输出严格 JSON：{"answer": "...", "cited": [1, 2]}，'
    "cited 是引用的片段编号（从 1 开始）。"
)


def format_context(chunks: list[SourceRef]) -> str:
    """把检索片段格式化为带编号的上下文。"""
    blocks: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        blocks.append(
            f"[{index}] 标题：{chunk.title}\n"
            f"位置：{chunk.heading_path}\n"
            f"原文：\n{chunk.text}"
        )
    return "\n\n".join(blocks)


def build_answer_messages(question: str, chunks: list[SourceRef]) -> list[dict[str, str]]:
    """构造 LLM 消息：system 约束 + user 问题与片段。"""
    user_content = f"课件片段：\n\n{format_context(chunks)}\n\n学员问题：{question}"
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
