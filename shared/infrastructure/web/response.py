"""统一响应封装（01 文档 §5.1，响应形状唯一）。

任何接口不得自定义响应结构，一律经 ok() / page_result()。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from shared.common.exception.codes import SUCCESS_MESSAGE
from shared.infrastructure.observability.tracing import get_trace_id


class ApiResponse(BaseModel):
    """统一响应体：{code, message, data, traceId}。"""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    code: int = 0
    message: str = SUCCESS_MESSAGE
    data: Any | None = None
    trace_id: str = Field(default="", alias="traceId")

    def to_payload(self) -> dict[str, Any]:
        """按 API 契约的 camelCase 输出。"""
        return self.model_dump(by_alias=True)


def ok(data: Any = None, message: str = SUCCESS_MESSAGE) -> ApiResponse:
    """成功响应。data 无数据时必须是 None（不返回 {}）。"""
    return ApiResponse(code=0, message=message, data=data, trace_id=get_trace_id())


def fail(code: int, message: str, data: Any = None) -> ApiResponse:
    """失败响应（由 api/handlers.py 调用）。"""
    return ApiResponse(code=int(code), message=message, data=data, trace_id=get_trace_id())


def page_result(
    items: list[Any],
    *,
    total: int,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """统一分页返回体（01 文档 §5.4）。"""
    return {
        "items": items,
        "total": total,
        "page": page,
        "pageSize": page_size,
    }
