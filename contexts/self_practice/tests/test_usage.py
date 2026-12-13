"""模型计量必须分阶段、并发安全、不泄露请求数据。"""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from structlog.testing import capture_logs

from contexts.self_practice.infrastructure.model_usage import measure_model
from contexts.self_practice.live_check import course_materials
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult


def test_usage_totals_count_concurrent_errors_and_missing_tokens():
    class Model(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            if messages[0]["content"] == "fail":
                raise TimeoutError("private failure")
            if messages[0]["content"] == "missing":
                return LLMResult(content="private")
            return LLMResult(content="private", prompt_tokens=4, completion_tokens=3)

    with capture_logs() as logs, measure_model(Model(), task_id="task", claim=2) as usage:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(usage.generate.chat, [[{"content": "private input"}]] * 20))
        usage.grade.chat([{"content": "missing"}])
        with pytest.raises(TimeoutError):
            usage.review.chat([{"content": "fail"}])
    report = logs[-1]
    assert report["event"] == "practice_model_usage" and report["claim"] == 2
    assert "private" not in str(report)
    assert report["calls"] == 22 and report["failure_rate"] == 1 / 22
    assert report["total_tokens"] == 140 and report["missing_usage"] == 1
    assert report["stages"]["generate"]["prompt_tokens"] == 80
    assert report["stages"]["review"]["failed"] == 1
    assert report["stages"]["grade"]["calls"] == 1


def test_course_sample_filters_metadata_and_rejects_cross_chapter(tmp_path):
    rows = [
        dict(
            chapterId="chapter",
            id=str(990000000000 + i),
            progress=13,
            title="章内标题",
            courseDocument="只发正文\nhttps://example.com/a\n手机号12345",
            summary="只发摘要\n账号 abc",
        )
        for i in range(8)
    ]
    path = tmp_path / "course.json"
    path.write_text(json.dumps(dict(data=dict(items=rows))), encoding="utf-8")
    assert course_materials("course-practice", path)[0] == {"videoId": "0", "courseDocument": "只发正文"}
    assert course_materials("course-exam", path)[0] == {
        "videoId": "0",
        "title": "章内标题",
        "summary": "只发摘要",
        "courseDocument": "只发正文",
    }
    rows[-1]["chapterId"] = "elsewhere"
    path.write_text(json.dumps(dict(data=dict(items=rows))), encoding="utf-8")
    with pytest.raises(ValueError, match="范围"):
        course_materials("course-exam", path)


@pytest.mark.parametrize("status", [401, 402, "local"])
def test_permanent_provider_failure_stops_only_this_task(status):
    import httpx

    from shared.common.exception.base import AppException, LLMUnavailableException
    from shared.infrastructure.llm.call_budget import DeepSeekBudgetExhausted

    class Model(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            record = super().chat(messages, **kwargs)
            if self.call_count > 1:
                return record
            if status == "local":
                raise DeepSeekBudgetExhausted("private")
            try:
                httpx.Response(
                    status, request=httpx.Request("POST", "https://example.test")
                ).raise_for_status()
            except httpx.HTTPStatusError as error:
                raise LLMUnavailableException("private") from error

    model = Model()
    with capture_logs() as logs, measure_model(model) as usage:
        with pytest.raises(AppException) as info:
            usage.grade.chat([])
        assert info.value.code == 50001 and "private" not in info.value.message
        with pytest.raises(LLMUnavailableException):
            usage.review.chat([])
        with pytest.raises(AppException):
            usage.generate.chat([])
        assert model.call_count == usage.snapshot()["calls"] == usage.snapshot()["failed"] == 1
    assert "private" not in str(logs)
    with measure_model(model) as fresh:
        fresh.generate.chat([])
    assert model.call_count == 2


def test_transient_unavailability_does_not_block_retry():
    from shared.common.exception.base import LLMUnavailableException

    class Model(FakeLLMAdapter):
        def chat(self, messages, **kwargs):
            record = super().chat(messages, **kwargs)
            if self.call_count == 1:
                raise LLMUnavailableException()
            return record

    with measure_model(Model()) as usage:
        with pytest.raises(LLMUnavailableException):
            usage.grade.chat([])
        usage.grade.chat([])
        assert usage.snapshot()["calls"] == 2 and usage.snapshot()["failed"] == 1
