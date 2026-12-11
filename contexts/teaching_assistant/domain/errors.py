"""teaching_assistant 领域异常（均可被 api/handlers.py 统一转成 {code,message,data,traceId}）。

domain 层允许依赖 shared.common（不属于 shared.infrastructure），
因此这里只引异常基类，不引入任何 IO 依赖。
"""

from __future__ import annotations

from shared.common.exception.base import AppException
from shared.common.exception.codes import ErrorCode


class ConversationStoreException(AppException):
    """助教会话记录读写失败（50000 / 500）。

    读写 `teaching_messages` 失败时由 infrastructure 抛出，application 捕获后可降级：
    读失败退回单轮问答，写失败只记事件、不丢弃已生成的答案。
    """

    code = ErrorCode.INTERNAL_ERROR
    default_message = "助教会话记录读写失败"
