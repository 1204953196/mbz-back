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

#: 泛指追问词：出现时说明问句可能没有带主题名词
GENERIC_TOPIC_WORDS = (
    "作用",
    "优点",
    "缺点",
    "好处",
    "坏处",
    "区别",
    "异同",
    "例子",
    "举例",
    "举个",
    "原理",
    "用途",
    "流程",
    "原因",
    "怎么用",
    "怎么办",
    "怎么样",
    "详细",
    "具体",
    "展开",
    "还有",
    "另外",
)

#: 虚词/提问套话：判断“去掉这些之后还有没有实义内容”
FILLER_PHRASES = (
    "有什么",
    "有没有",
    "是什么",
    "什么",
    "怎么",
    "如何",
    "为什么",
    "哪些",
    "哪个",
    "多少",
    "可以",
    "帮我",
    "一下",
    "能",
    "做",
    "用",
    "个",
    "和",
    "与",
    "及",
    "以及",
    "是",
    "的",
    "吗",
    "呢",
    "啊",
    "了",
    "请",
)

#: 去掉填充词后仍剩下的字符数达到该值，即认为问句自带主题
RESIDUAL_MIN_CHARS = 2


def residual_content(question: str) -> str:
    """去掉虚词与提问套话后剩下的实义内容。"""
    residual = (question or "").strip()
    for phrase in FILLER_PHRASES + GENERIC_TOPIC_WORDS:
        residual = residual.replace(phrase, "")
    return residual.strip(" 　，。？！?!、；;：:…·")


def needs_history_context(question: str) -> bool:
    """判断问句是否依赖上一轮上下文（纯规则，确定性）。

    判据：
    1. 以指代词开头（它/该/此/刚才…）→ 追问；
    2. 句中含指代标记（这个/那个/上一条…）→ 追问；
    3. 去掉虚词与泛指词后不剩实义内容（`有什么作用`、`优点呢`）→ 追问；
    4. 还能剩下主题词（`MVC架构有什么优点` 剩 `MVC架构`）→ 自带主题，不补全。

    反例（不应补全）："什么是知识图谱？""MCP 是什么？""MVC架构有什么优点"。
    """
    text = (question or "").strip()
    if not text:
        return False
    if text.startswith(FOLLOW_UP_PREFIXES):
        return True
    if any(marker in text for marker in FOLLOW_UP_MARKERS):
        return True
    return len(residual_content(text)) < RESIDUAL_MIN_CHARS


def last_user_question(history: list[ConversationMessage] | None) -> str:
    """取历史中最近一条用户提问（历史不含本轮问题）。"""
    for message in reversed(history or []):
        if message.role == "user":
            text = (message.message or "").strip()
            if text:
                return text
    return ""


def topic_anchor(history: list[ConversationMessage] | None) -> str:
    """取最近一条“自带主题”的用户提问，跳过本身也是追问的句子。

    连续追问（`有什么作用` → `有什么优点`）时，上一轮用户消息本身没有主题，
    拿它去拼接只会得到两条无主语的查询，检索必然 0 命中；
    所以要往回找到真正的主题句（例如更早的 `MCP 是什么？`）。
    """
    for message in reversed(history or []):
        if message.role != "user":
            continue
        text = (message.message or "").strip()
        if not text or needs_history_context(text):
            continue
        return text
    return ""


def build_retrieval_query(question: str, history: list[ConversationMessage] | None) -> str:
    """追问时把主题锚点拼进来，否则原样返回。

    拼接而不是替换：既有指代对象，也保留本轮关注点，向量检索两边都能命中。
    历史里找不到自带主题的提问时不做拼接（拼两条无主语查询只会更差）。
    """
    text = (question or "").strip()
    if not history or not needs_history_context(text):
        return text
    anchor = topic_anchor(history)
    if not anchor or anchor == text:
        return text
    return f"{anchor} {text}"
