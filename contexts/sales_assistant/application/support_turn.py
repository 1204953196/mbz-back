"""FAQ 和留资分支只读取本轮输入，不依赖 HTTP 或会话历史。"""

from typing import Protocol


class SupportTurn(Protocol):
    @property
    def message(self) -> str: ...

    @property
    def conversation_id(self) -> str: ...

    @property
    def user_id(self) -> str | None: ...
