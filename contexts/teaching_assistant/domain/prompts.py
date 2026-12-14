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
    "你是课程答疑助教，用中文口语化的老师口吻回答学生，像当面讲课而不是念讲义。"
    "只能依据下面给出的课件片段，禁止引入片段之外的事实，禁止编造数据、结论或例子。"
    "片段没有直接写出的结论可以归纳，但必须完全由片段内容推出；一旦需要片段外的知识，就视为无法回答。"
    "如果课件片段里没有直接答案，就不要回答：不要用常识、猜测、类比或“我猜/应该是”来补全，"
    "直接返回固定话术，cited 设为 []。"
    "回答结构：先用一句话给结论，再用 2~3 条要点讲清楚（可用 ①②③ 或短横线）；"
    "不要逐句复述原文，不要反复出现“课件提到”“此外”“因此”这类套话，"
    "也不要每道题都用同一个开头。"
    "结尾用一行简短标注依据，例如“（依据：MVC 架构分层，第 1 页）”。"
    "只有片段与问题基本无关、无法做任何归纳时，才把 answer 设为固定话术："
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
