"""异常基类：AppException + 语义化子类（自带 code 与 HTTP 状态）。

业务异常一律继承 AppException 的语义化子类，由 api/handlers.py 统一转成
{code, message, data, traceId} 结构；禁止裸 raise Exception。
"""

from __future__ import annotations

from typing import Any

from shared.common.exception.codes import ErrorCode, http_status_of


class AppException(Exception):
    """业务异常基类。

    Attributes:
        code: 业务错误码（ErrorCode 或 int）
        message: 可直接展示给用户的中文提示
        data: 附加数据，默认 None（响应 data 字段无数据时必须是 null，不返回 {}）
    """

    code: int = ErrorCode.INTERNAL_ERROR
    default_message: str = "服务异常，请稍后重试"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: int | None = None,
        data: Any = None,
    ) -> None:
        self.code = int(code if code is not None else self.code)
        self.message = message or self.default_message
        self.data = data
        super().__init__(self.message)

    @property
    def http_status(self) -> int:
        """HTTP 状态码，由错误码推导，保证 code 与 HTTP 同时正确。"""
        return http_status_of(self.code)

    def to_dict(self) -> dict[str, Any]:
        """转成可序列化的错误信息。"""
        return {"code": self.code, "message": self.message, "data": self.data}

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"{type(self).__name__}(code={self.code}, message={self.message!r})"


class BadRequestException(AppException):
    """请求参数非法（40000 / 400）。"""

    code = ErrorCode.BAD_REQUEST
    default_message = "请求参数不合法"


class UnauthorizedException(AppException):
    """未认证（40100 / 401）。本期仅预留。"""

    code = ErrorCode.UNAUTHORIZED
    default_message = "未认证"


class ForbiddenException(AppException):
    """无权限（40300 / 403）。本期仅预留。"""

    code = ErrorCode.FORBIDDEN
    default_message = "无权访问该资源"


class NotFoundException(AppException):
    """资源不存在（40400 / 404）。"""

    code = ErrorCode.NOT_FOUND
    default_message = "资源不存在"


class ConflictException(AppException):
    """状态冲突（40900 / 409），如重复提交同一练习。"""

    code = ErrorCode.CONFLICT
    default_message = "当前状态不允许该操作"


class BusinessRuleViolationException(AppException):
    """业务规则不满足（42200 / 422）。"""

    code = ErrorCode.BUSINESS_RULE_VIOLATION
    default_message = "不满足业务规则"


class DailyQuotaExceededException(BusinessRuleViolationException):
    """每日出题次数超限（42201 / 429）。"""

    code = ErrorCode.DAILY_QUOTA_EXCEEDED
    default_message = "今日出题次数已达上限"


class ContentMissingException(BusinessRuleViolationException):
    """内容缺失，需教研补录（42202 / 422）。"""

    code = ErrorCode.CONTENT_MISSING
    default_message = "内容缺失，请联系教研补录"


class InternalErrorException(AppException):
    """服务端内部错误（50000 / 500）。"""

    code = ErrorCode.INTERNAL_ERROR
    default_message = "服务异常，请稍后重试"


class LLMUnavailableException(AppException):
    """LLM 服务不可用（50001 / 503）。"""

    code = ErrorCode.LLM_UNAVAILABLE
    default_message = "大模型服务暂时不可用，请稍后重试"


class LLMInvalidOutputException(AppException):
    """LLM 输出不合规，重试 1 次后仍失败（50002 / 500）。"""

    code = ErrorCode.LLM_INVALID_OUTPUT
    default_message = "大模型输出解析失败"


class GradingDegradedException(AppException):
    """批改降级，转人工（50003 / 500）。"""

    code = ErrorCode.GRADING_DEGRADED
    default_message = "批改异常，已转人工"
