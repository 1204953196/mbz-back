"""全局异常处理：所有异常 -> 统一响应 {code, message, data, traceId}。

铁律（01 文档 §5.3）：业务异常必须由 AppException 子类抛出，
禁止在 route 里手写 try/except 返回 dict。
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from shared.common.exception.base import AppException
from shared.common.exception.codes import code_of_status, http_status_of
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.observability.tracing import get_trace_id
from shared.infrastructure.web.response import fail

logger = get_logger(__name__)


def _response(status_code: int, code: int, message: str, data=None) -> JSONResponse:
    """按统一结构构造错误响应。"""
    payload = fail(code, message, data).to_payload()
    return JSONResponse(status_code=status_code, content=payload)


def register_exception_handlers(app: FastAPI) -> None:
    """注册全局异常处理器。"""

    @app.exception_handler(AppException)
    async def handle_app_exception(request: Request, exc: AppException) -> JSONResponse:
        """业务异常：code 与 HTTP 状态码同时正确。"""
        logger.warning(
            "event=app_exception",
            code=exc.code,
            path=request.url.path,
            method=request.method,
            trace_id=get_trace_id(),
        )
        return _response(exc.http_status, exc.code, exc.message, exc.data)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        """请求体/查询参数校验失败 -> 400 / 40000。"""
        detail = [
            {"loc": [str(part) for part in item.get("loc", [])], "msg": item.get("msg", "")}
            for item in exc.errors()
        ]
        logger.warning("event=validation_error", path=request.url.path, trace_id=get_trace_id())
        return _response(400, 40000, "请求参数不合法", detail)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        """HTTP 异常：按状态码映射到冻结错误码字典。"""
        status = int(exc.status_code)
        code = code_of_status(status)
        message = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return _response(status, code, message, None)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        """未预期异常 -> 500 / 50000，不泄露堆栈。"""
        logger.error(
            "event=unhandled_exception",
            path=request.url.path,
            method=request.method,
            error_type=type(exc).__name__,
            trace_id=get_trace_id(),
        )
        return _response(500, 50000, "服务异常，请稍后重试", None)


__all__ = ["register_exception_handlers", "http_status_of"]
