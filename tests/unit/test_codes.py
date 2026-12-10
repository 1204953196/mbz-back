"""错误码字典与异常体系单测（01 文档 §5.3）。"""

from __future__ import annotations

import pytest

from shared.common.exception.base import (
    AppException,
    BadRequestException,
    BusinessRuleViolationException,
    ConflictException,
    ContentMissingException,
    DailyQuotaExceededException,
    ForbiddenException,
    GradingDegradedException,
    InternalErrorException,
    LLMInvalidOutputException,
    LLMUnavailableException,
    NotFoundException,
    UnauthorizedException,
)
from shared.common.exception.codes import ErrorCode, http_status_of


def test_error_code_count_is_frozen():
    """错误码字典冻结为 13 个（含 SUCCESS）。"""
    assert len(list(ErrorCode)) == 13


def test_error_codes_are_unique():
    """错误码值不重复。"""
    values = [int(code) for code in ErrorCode]
    assert len(values) == len(set(values))


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (ErrorCode.SUCCESS, 200),
        (ErrorCode.BAD_REQUEST, 400),
        (ErrorCode.UNAUTHORIZED, 401),
        (ErrorCode.FORBIDDEN, 403),
        (ErrorCode.NOT_FOUND, 404),
        (ErrorCode.CONFLICT, 409),
        (ErrorCode.BUSINESS_RULE_VIOLATION, 422),
        (ErrorCode.DAILY_QUOTA_EXCEEDED, 429),
        (ErrorCode.CONTENT_MISSING, 422),
        (ErrorCode.INTERNAL_ERROR, 500),
        (ErrorCode.LLM_UNAVAILABLE, 503),
        (ErrorCode.LLM_INVALID_OUTPUT, 500),
        (ErrorCode.GRADING_DEGRADED, 500),
    ],
)
def test_http_status_mapping(code, status):
    """code 与 HTTP 状态码必须同时正确。"""
    assert http_status_of(code) == status


def test_unknown_code_falls_back_to_500():
    assert http_status_of(99999) == 500


@pytest.mark.parametrize(
    ("exc_cls", "code", "status"),
    [
        (BadRequestException, ErrorCode.BAD_REQUEST, 400),
        (UnauthorizedException, ErrorCode.UNAUTHORIZED, 401),
        (ForbiddenException, ErrorCode.FORBIDDEN, 403),
        (NotFoundException, ErrorCode.NOT_FOUND, 404),
        (ConflictException, ErrorCode.CONFLICT, 409),
        (BusinessRuleViolationException, ErrorCode.BUSINESS_RULE_VIOLATION, 422),
        (DailyQuotaExceededException, ErrorCode.DAILY_QUOTA_EXCEEDED, 429),
        (ContentMissingException, ErrorCode.CONTENT_MISSING, 422),
        (InternalErrorException, ErrorCode.INTERNAL_ERROR, 500),
        (LLMUnavailableException, ErrorCode.LLM_UNAVAILABLE, 503),
        (LLMInvalidOutputException, ErrorCode.LLM_INVALID_OUTPUT, 500),
        (GradingDegradedException, ErrorCode.GRADING_DEGRADED, 500),
    ],
)
def test_exception_subclasses_carry_code_and_status(exc_cls, code, status):
    """抛错能自动带出 code 与 HTTP 状态。"""
    exc = exc_cls()
    assert exc.code == code
    assert exc.http_status == status
    assert exc.message  # 默认中文提示可展示
    assert isinstance(exc, AppException)


def test_exception_accepts_custom_message_and_code():
    exc = AppException("自定义提示", code=ErrorCode.NOT_FOUND)
    assert exc.message == "自定义提示"
    assert exc.code == 40400
    assert exc.to_dict()["data"] is None


def test_daily_quota_is_business_rule_subclass():
    assert issubclass(DailyQuotaExceededException, BusinessRuleViolationException)
    assert issubclass(ContentMissingException, BusinessRuleViolationException)
