"""多轮检索查询构造（纯函数、确定性，不交给 LLM 改写）。

追问（如“它有什么优点？”）单独拿去检索必然无命中——课件索引里没有“它”。
这里按固定规则把上一轮的用户问题拼进检索查询，保证可复现、可单测、无额外调用成本。
"""

from __future__ import annotations

from contexts.teaching_assistant.domain.models import ConversationMessage

#: 以这些词开头视为追问（缺主语/指代）
FOLLOW_UP_PREFIXES = ("它", "它们", "他", "她", "该", "此", "其", "上述", "刚才", "接着")

#: 句中出现这些词同样视为追问
FOLLOW_UP_MARKERS = ("这个", "那个", "上面", "刚才", "前面", "上一条", "刚说", "上述")


def needs_history_context(question: str) -> bool:
    """判断问句是否依赖上一轮上下文。"""
    text = (question or "").strip()
    if not text:
        return False
    if text.startswith(FOLLOW_UP_PREFIXES):
        return True
    return any(marker in text for marker in FOLLOW_UP_MARKERS)


def last_user_question(history: list[ConversationMessage] | None) -> str:
    """取历史中最近一条用户提问（历史不含本轮问题）。"""
    for message in reversed(history or []):
        if message.role == "user":
            text = (message.message or "").strip()
            if text:
                return text
    return ""


def build_retrieval_query(question: str, history: list[ConversationMessage] | None) -> str:
    """追问时把上一轮问题拼进来，否则原样返回。

    拼接而不是替换：既有指代对象，也保留本轮关注点，向量检索两边都能命中。
    """
    text = (question or "").strip()
    if not history or not needs_history_context(text):
        return text
    previous = last_user_question(history)
    if not previous or previous == text:
        return text
    return f"{previous} {text}"
