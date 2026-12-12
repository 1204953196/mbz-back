"""API 契约一致性单测：02 文档 `6.4 的 JSON 示例 vs Pydantic 契约模型。

做法：从契约原文里直接抽出 `6.4 各接口的请求 / 响应 JSON 示例，
逐字段与 api/contracts/ 下的模型比对（递归进入嵌套模型与模型列表）：

- 示例里有、模型里没有的字段 -> 失败（如 practice 详情的 answers[].answer）
- 字段名按 alias（camelCase）比对，DB/模型侧用 snake_case

契约改了而接口没跟上，本测试立即失败。
"""

from __future__ import annotations

import json
import re
import typing
from pathlib import Path

import pytest
from pydantic import BaseModel

from api.contracts.admin import (
    KbReviewRequest,
    KbReviewResponse,
    KbSearchTestRequest,
    KbSearchTestResponse,
    KbSettingsDTO,
    KbSettingsUpdateRequest,
    KbUploadResponse,
    SalesLeadListResponse,
)
from api.contracts.analytics import AnalyticsBoardResponse
from api.contracts.practice import (
    AvailableVideosResponse,
    ChapterExamRequest,
    PracticeDetailResponse,
    PracticeHistoryResponse,
    PracticeStartRequest,
    PracticeStartResponse,
    PracticeSubmitRequest,
    PracticeSubmitResponse,
)
from api.contracts.sales import SalesChatRequest, SalesChatResponse
from api.contracts.teaching import TeachingAskRequest, TeachingAskResponse

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "docs" / "02-统一字段与数据契约.md"

INLINE_CODE_RE = re.compile(chr(96) + r"([^" + chr(96) + r"\n]+)" + chr(96))
HEADING_RE = re.compile(
    r"\*\*([A-Z]+)\s+" + chr(96) + r"([^" + chr(96) + r"]+)" + chr(96) + r"\*\*"
)

#: 接口 -> (请求模型, 响应 data 模型)；None 表示该接口无请求体
API_MODELS: dict[tuple[str, str], tuple[type[BaseModel] | None, type[BaseModel]]] = {}

#: 接口 -> (请求模型, 响应 data 模型)；None 表示该接口无请求体。
#: 必须是模块级常量：parametrize 在收集阶段求值，装载必须早于装饰器。
API_MODELS.update(
    {
        ("POST", "/api/v1/sales/chat"): (SalesChatRequest, SalesChatResponse),
        ("POST", "/api/v1/teaching/ask"): (TeachingAskRequest, TeachingAskResponse),
        ("GET", "/api/v1/practice/available-videos"): (None, AvailableVideosResponse),
        ("POST", "/api/v1/practice/start"): (PracticeStartRequest, PracticeStartResponse),
        ("POST", "/api/v1/practice/submit"): (PracticeSubmitRequest, PracticeSubmitResponse),
        ("POST", "/api/v1/practice/chapter-exam"): (ChapterExamRequest, PracticeStartResponse),
        ("GET", "/api/v1/practice/history"): (None, PracticeHistoryResponse),
        ("GET", "/api/v1/practice/{practiceId}"): (None, PracticeDetailResponse),
        ("GET", "/api/v1/analytics/student/{studentId}"): (None, AnalyticsBoardResponse),
        # D-18：后台管理接口（02 文档 §6.5 已冻结示例）
        ("POST", "/api/v1/admin/kb/documents"): (None, KbUploadResponse),
        ("POST", "/api/v1/admin/kb/documents/{documentId}/review"): (
            KbReviewRequest,
            KbReviewResponse,
        ),
        ("POST", "/api/v1/admin/kb/search-test"): (KbSearchTestRequest, KbSearchTestResponse),
        ("PUT", "/api/v1/admin/kb/settings/{kbType}"): (KbSettingsUpdateRequest, KbSettingsDTO),
        ("GET", "/api/v1/admin/sales/leads"): (None, SalesLeadListResponse),
    }
)


def _unwrap(annotation):
    """剥掉 Optional / Union，取出真实类型。"""
    origin = typing.get_origin(annotation)
    args = typing.get_args(annotation)
    if origin is typing.Union or (origin is not None and origin.__class__.__name__ == "UnionType"):
        remaining = [a for a in args if a is not type(None)]
        return remaining[0] if len(remaining) == 1 else None
    return annotation


def _check_value(annotation, value, path: str, problems: list[str]) -> None:
    """按类型递归校验示例结构。"""
    annotation = _unwrap(annotation)
    if annotation is None:
        return
    origin = typing.get_origin(annotation)
    if origin is list:
        args = typing.get_args(annotation)
        if args and isinstance(value, list):
            for index, item in enumerate(value):
                _check_value(args[0], item, f"{path}[{index}]", problems)
        return
    if origin is dict:
        return
    if isinstance(annotation, type) and issubclass(annotation, BaseModel) and isinstance(value, dict):
        _check_model(annotation, value, path, problems)


def _check_model(model: type[BaseModel], example: dict, path: str, problems: list[str]) -> None:
    aliases = {}
    for name, field in model.model_fields.items():
        alias = field.alias or name
        aliases[alias] = (name, field)
    for key, value in example.items():
        if key not in aliases:
            problems.append(f"{path}.{key} 模型缺该字段")
            continue
        _name, field = aliases[key]
        _check_value(field.annotation, value, f"{path}.{key}", problems)


def _parse_api_examples() -> dict[tuple[str, str], dict]:
    """从 `6.4 抽出每个接口的 {'request': {...}, 'response': {...}}。

    契约里用 {...} 表示省略的内容（不是合法 JSON），这里替换成空对象：
    字段是否存在于模型仍然会被校验，被省略的内部结构不校验。
    """
    text = CONTRACT.read_text(encoding="utf-8")
    begin = text.index("### 6.4 各接口请求/响应")
    end = text.index("## 7. 前端 TS 类型", begin)
    section = text[begin:end]

    result: dict[tuple[str, str], dict] = {}
    current: tuple[str, str] | None = None
    for line in section.splitlines():
        heading = HEADING_RE.search(line)
        if heading:
            current = (heading.group(1), heading.group(2).strip())
            result[current] = {"request": None, "response": None}
            continue
        if current is None:
            continue
        entry = result[current]
        spans = INLINE_CODE_RE.findall(line)
        has_json_span = any(span.strip().startswith("{") for span in spans)
        if "响应" in line and has_json_span:
            entry["mentions_response"] = True
        if "请求" in line and has_json_span:
            entry["mentions_request"] = True
        for span in spans:
            span = span.strip()
            if not span.startswith("{"):
                continue
            try:
                payload = json.loads(span.replace("{...}", "{}"))
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            prefix = line[: line.find(span)]
            if "响应" in prefix:
                entry["response"] = payload
            elif "请求" in prefix:
                entry["request"] = payload
    return result


@pytest.fixture(scope="module")
def api_examples() -> dict[tuple[str, str], dict]:
    return _parse_api_examples()


def test_contract_covers_all_business_and_admin_interfaces(api_examples):
    """契约里 9 个业务接口 + 5 个后台接口都要能解析出示例。"""
    assert set(API_MODELS) == set(api_examples), (
        f"契约示例缺失或多余：{set(API_MODELS) ^ set(api_examples)}"
    )
    for key, examples in api_examples.items():
        # 契约里写了响应示例就必须能解析出来，防止解析器静默失效
        if examples.get("mentions_response"):
            assert examples.get("response") is not None, f"{key} 契约有响应示例但未解析出来"


@pytest.mark.parametrize("key", sorted(API_MODELS))
def test_response_shape_matches_contract(api_examples, key):
    """响应 data 的每个字段（含嵌套）模型都必须支持。"""
    request_model, response_model = API_MODELS[key]
    example = api_examples[key].get("response")
    if example is None:
        pytest.skip(f"契约未给出 {key} 的响应示例（如复用其他接口）")
    problems: list[str] = []
    _check_model(response_model, example, "data", problems)
    assert not problems, f"{key} 响应与契约不一致：\n" + "\n".join(problems)


@pytest.mark.parametrize("key", sorted(API_MODELS))
def test_request_shape_matches_contract(api_examples, key):
    """请求体的每个字段模型都必须支持。"""
    request_model, _response_model = API_MODELS[key]
    if request_model is None:
        pytest.skip("该接口无请求体")
    example = api_examples[key].get("request")
    if example is None:
        pytest.skip("契约未给出该接口的请求示例")
    problems: list[str] = []
    _check_model(request_model, example, "body", problems)
    assert not problems, f"{key} 请求与契约不一致：\n" + "\n".join(problems)
