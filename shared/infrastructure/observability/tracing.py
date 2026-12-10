"""链路 ID：ContextVar 贯穿请求，回写响应头 X-Trace-Id。"""

from __future__ import annotations

import uuid
from contextvars import ContextVar

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

TRACE_ID_LENGTH = 12
TRACE_ID_HEADER = "X-Trace-Id"

#: 当前请求的 trace_id
trace_id_var: ContextVar[str] = ContextVar("trace_id", default="")


def new_trace_id() -> str:
    """生成 12 位十六进制 trace_id。"""
    return uuid.uuid4().hex[:TRACE_ID_LENGTH]


def get_trace_id() -> str:
    """取当前上下文的 trace_id（无上下文时返回空串）。"""
    return trace_id_var.get()


def set_trace_id(value: str) -> str:
    """设置当前上下文的 trace_id，返回设置前的值。"""
    return trace_id_var.set(value)


def reset_trace_id(token) -> None:
    """还原 trace_id 上下文。"""
    try:
        trace_id_var.reset(token)
    except ValueError:  # pragma: no cover - 跨上下文还原
        trace_id_var.set("")


class TraceIdMiddleware(BaseHTTPMiddleware):
    """为每个请求分配 trace_id，并回写 X-Trace-Id 响应头。"""

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming = request.headers.get(TRACE_ID_HEADER, "")
        trace_id = incoming.strip() or new_trace_id()
        token = set_trace_id(trace_id)
        request.state.trace_id = trace_id
        try:
            response = await call_next(request)
        finally:
            reset_trace_id(token)
        response.headers[TRACE_ID_HEADER] = trace_id
        return response
