"""错误码字典（01 文档 §5.3 冻结口径，13 个错误码）。

全组唯一：任何接口不得自造 code / message 结构。
code 与 HTTP 状态码必须同时正确。
"""

from __future__ import annotations

from enum import IntEnum


class ErrorCode(IntEnum):
    """业务错误码字典。"""

    SUCCESS = 0

    # --- 4xx 客户端问题 ---
    BAD_REQUEST = 40000
    UNAUTHORIZED = 40100
    FORBIDDEN = 40300
    NOT_FOUND = 40400
    CONFLICT = 40900
    BUSINESS_RULE_VIOLATION = 42200
    DAILY_QUOTA_EXCEEDED = 42201
    CONTENT_MISSING = 42202

    # --- 5xx 服务端问题 ---
    INTERNAL_ERROR = 50000
    LLM_UNAVAILABLE = 50001
    LLM_INVALID_OUTPUT = 50002
    GRADING_DEGRADED = 50003


#: 错误码 -> HTTP 状态码（01 文档 §5.2 / §5.3）
HTTP_STATUS_BY_CODE: dict[int, int] = {
    ErrorCode.SUCCESS: 200,
    ErrorCode.BAD_REQUEST: 400,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.BUSINESS_RULE_VIOLATION: 422,
    ErrorCode.DAILY_QUOTA_EXCEEDED: 429,
    ErrorCode.CONTENT_MISSING: 422,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.LLM_UNAVAILABLE: 503,
    ErrorCode.LLM_INVALID_OUTPUT: 500,
    ErrorCode.GRADING_DEGRADED: 500,
}


def http_status_of(code: int) -> int:
    """取错误码对应的 HTTP 状态码，未知错误码统一 500。"""
    return HTTP_STATUS_BY_CODE.get(int(code), 500)


def code_of_status(status_code: int) -> int:
    """取 HTTP 状态码对应的错误码（用于 StarletteHTTPException 兜底）。"""
    for code, status in HTTP_STATUS_BY_CODE.items():
        if status == int(status_code):
            return int(code)
    return int(ErrorCode.INTERNAL_ERROR)


# 便于直接引用的模块级常量
SUCCESS = ErrorCode.SUCCESS
BAD_REQUEST = ErrorCode.BAD_REQUEST
UNAUTHORIZED = ErrorCode.UNAUTHORIZED
FORBIDDEN = ErrorCode.FORBIDDEN
NOT_FOUND = ErrorCode.NOT_FOUND
CONFLICT = ErrorCode.CONFLICT
BUSINESS_RULE_VIOLATION = ErrorCode.BUSINESS_RULE_VIOLATION
DAILY_QUOTA_EXCEEDED = ErrorCode.DAILY_QUOTA_EXCEEDED
CONTENT_MISSING = ErrorCode.CONTENT_MISSING
INTERNAL_ERROR = ErrorCode.INTERNAL_ERROR
LLM_UNAVAILABLE = ErrorCode.LLM_UNAVAILABLE
LLM_INVALID_OUTPUT = ErrorCode.LLM_INVALID_OUTPUT
GRADING_DEGRADED = ErrorCode.GRADING_DEGRADED

#: 成功响应固定文案
SUCCESS_MESSAGE = "ok"
