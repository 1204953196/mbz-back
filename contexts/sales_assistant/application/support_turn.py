"""FAQ 和留资分支只读取本轮输入，不依赖 HTTP 或会话历史。"""

from dataclasses import dataclass
from typing import Protocol


class SupportTurn(Protocol):
    @property
    def message(self) -> str: ...

    @property
    def conversation_id(self) -> str: ...

    @property
    def user_id(self) -> str | None: ...


@dataclass(frozen=True)
class FaqAnswer:
    reply: str
    title: str | None = None
    #: 来源类型（D-20）：faq = 已审核 FAQ 直答，kb = 向量资料检索
    source_type: str = "faq"
    #: 来源明细（D-20）：kb 通道带 documentId / headingPath / score
    source_ref: dict | None = None
