"""知识库检索配置（阈值 / topK）的单一来源约束。

背景：后台资料库页面显示的阈值、营销助手实际过滤用的阈值、智能助教实际过滤用的阈值
曾经是三套口径——页面写 0.35，助教线上按 0.45 过滤，后台改阈值看不出效果。
现在统一到 shared/infrastructure/retrieval/kb_settings.py，这里用断言钉住：

- 助教库默认阈值必须等于 teaching_assistant 的 VECTOR_SCORE_THRESHOLD（防止两边漂移）；
- 每库默认阈值口径固定；
- 有配置行用行值，没有配置行用每库默认（读时生效）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from shared.infrastructure.config import get_settings
from shared.infrastructure.retrieval.kb_settings import (
    TEACHING_MIN_THRESHOLD,
    default_kb_settings,
    load_kb_settings,
)


class _FakeSession:
    """假会话：scalar() 直接返回给定行（不碰 DB / 网络）。"""

    def __init__(self, row: Any) -> None:
        self._row = row

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def scalar(self, statement: Any) -> Any:
        return self._row


class _FakeFactory:
    def __init__(self, row: Any) -> None:
        self._row = row

    def __call__(self) -> _FakeSession:
        return _FakeSession(self._row)


def test_teaching_default_threshold_matches_teaching_domain_constant():
    """助教库默认阈值必须等于组员3 的 VECTOR_SCORE_THRESHOLD。

    shared 不能 import contexts（shared-isolated 契约），所以只能靠断言钉住：
    两边不一致时，教案语料无关问题的最高分（约 0.41）会被 0.35 放进来，
    低置信度兜底失效。
    """
    from contexts.teaching_assistant.domain.constants import VECTOR_SCORE_THRESHOLD

    assert TEACHING_MIN_THRESHOLD == VECTOR_SCORE_THRESHOLD


def test_default_kb_settings_per_library():
    """每库默认阈值 / topK：营销用全局默认，助教抬到课程语料校准值。"""
    settings = get_settings()

    sales_threshold, sales_top_k = default_kb_settings("sales")
    assert sales_threshold == settings.kb_default_threshold
    assert sales_top_k == settings.kb_default_top_k

    teaching_threshold, teaching_top_k = default_kb_settings("teaching")
    assert teaching_threshold == max(settings.kb_default_threshold, TEACHING_MIN_THRESHOLD)
    assert teaching_top_k == settings.kb_default_top_k


def test_load_kb_settings_prefers_existing_row():
    """有配置行时用行里的值（后台改完读时生效）。"""
    row = {"threshold": 0.52, "top_k": 8}

    assert load_kb_settings(_FakeFactory(row), "teaching") == (0.52, 8)


def test_load_kb_settings_reads_orm_style_row():
    """ORM 行（模型实例）同样要能读到值：真实 DB 查询返回的就是它。"""
    row = SimpleNamespace(threshold=0.5, top_k=6)

    assert load_kb_settings(_FakeFactory(row), "sales") == (0.5, 6)


def test_load_kb_settings_falls_back_to_library_default():
    """没有配置行时用每库默认，和后台页面显示的默认值一致。"""
    assert load_kb_settings(_FakeFactory(None), "teaching") == default_kb_settings("teaching")
    assert load_kb_settings(_FakeFactory(None), "sales") == default_kb_settings("sales")
