"""知识库检索配置（阈值 / topK）的读取口径。

**唯一事实来源**：后台写入 `kb_retrieval_settings`（每库一行），读取时按 kbType 取；
没有配置行时用各库默认阈值 / topK。

为什么默认值放在 shared 而不是各 context 里：
- 后台资料库页面要显示「当前生效阈值」，助教 / 营销两个 context 又不能互相 import
  （contexts-independent 契约），只有 shared 能同时被三方看到；
- 默认值与各 context 的历史常量可能漂移，tests/unit/test_kb_settings.py 用断言钉住。

助教库默认 0.45：课程语料里无关问题的最高分实测约 0.41
（「今天天气怎么样」0.3733、「如何安装 Python 环境变量」0.4106），
0.35 会让无关片段进 prompt，破坏 06 任务卡 §4.2 的低置信度兜底。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.kb import KbRetrievalSetting
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 助教库阈值下限（课程语料实测校准；与 teaching_assistant 的 VECTOR_SCORE_THRESHOLD 对齐）
TEACHING_MIN_THRESHOLD = 0.45


def default_kb_settings(kb_type: str) -> tuple[float, int]:
    """某库在没有配置行时的默认（阈值, topK）。

    营销库用全局默认（0.35 / 5）；助教库在全局默认之上再抬到
    TEACHING_MIN_THRESHOLD，保证「页面显示值 == 线上生效值」且不牺牲答疑质量。
    """
    settings = get_settings()
    threshold = float(settings.kb_default_threshold)
    top_k = int(settings.kb_default_top_k)
    if kb_type == "teaching":
        threshold = max(threshold, TEACHING_MIN_THRESHOLD)
    return threshold, top_k


def _row_value(row: Any, key: str) -> Any:
    """取配置行里的字段：ORM 行取属性，仓储字典取 key。

    两种形态在项目里都存在（shared 直接查表拿 ORM 实例，admin_console 仓储返回
    snake_case 字典），统一在这里取值，调用方不必各写一套。
    """
    if isinstance(row, dict):
        return row.get(key)
    return getattr(row, key, None)


def load_kb_settings(session_factory: Any, kb_type: str) -> tuple[float, int]:
    """读某库当前生效的（阈值, topK）：有配置行用行值，否则用默认。

    读库失败不静默：记 ERROR 日志后回落到默认阈值（检索不至于整个不可用），
    与 admin_console 侧读到行值时的口径一致。
    """
    default_threshold, default_top_k = default_kb_settings(kb_type)
    try:
        with session_factory() as session:
            row = session.scalar(
                select(KbRetrievalSetting).where(KbRetrievalSetting.kb_type == kb_type)
            )
    except SQLAlchemyError as exc:
        logger.error(
            "event=kb_settings_read_failed",
            kb_type=kb_type,
            error_type=type(exc).__name__,
        )
        return default_threshold, default_top_k
    if row is None:
        return default_threshold, default_top_k
    threshold = _row_value(row, "threshold")
    top_k = _row_value(row, "top_k")
    if threshold is None or top_k is None:
        return default_threshold, default_top_k
    return float(threshold), int(top_k)
