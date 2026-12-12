"""答疑 prompt 模板（06 任务卡 §4.2）。

application 层禁止拼 prompt，模板集中在这里；只允许基于给定片段回答。
"""

from __future__ import annotations

from contexts.teaching_assistant.domain.constants import (
    FALLBACK_ANSWER,
    HISTORY_MESSAGE_MAX_CHARS,
)
from contexts.teaching_assistant.domain.models import ConversationMessage, SourceRef

_SYSTEM_PROMPT = (
    "你是课程答疑助教。只能依据下面给出的课件片段回答，"
    "禁止使用片段之外的知识，禁止编造。"
    "如果片段不足以回答，请把 answer 设为固定话术："
    f"“{FALLBACK_ANSWER}”，cited 设为 []。"
    "最近对话只用于理解指代与追问（例如“它的缺点呢”），"
    "不得把历史回答当作课件依据。"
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


def format_history(history: list[ConversationMessage]) -> str:
    """把最近对话格式化为带说话人的块；超过上限的消息截断，保证确定性。"""
    lines: list[str] = []
    for message in history:
        text = (message.message or "").strip().replace("\n", " ")
        if not text:
            continue
        if len(text) > HISTORY_MESSAGE_MAX_CHARS:
            text = text[:HISTORY_MESSAGE_MAX_CHARS] + "…"
        speaker = "学员" if message.role == "user" else "助教"
        lines.append(f"{speaker}：{text}")
    return "\n".join(lines)


def build_answer_messages(
    question: str,
    chunks: list[SourceRef],
    history: list[ConversationMessage] | None = None,
) -> list[dict[str, str]]:
    """构造 LLM 消息：system 约束 + user（最近对话 + 片段 + 问题）。"""
    parts: list[str] = []
    history_block = format_history(history or [])
    if history_block:
        parts.append(f"最近对话：\n{history_block}")
    parts.append(f"课件片段：\n\n{format_context(chunks)}")
    parts.append(f"学员问题：{question}")
    user_content = "\n\n".join(parts)
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
