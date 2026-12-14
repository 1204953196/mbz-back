"""知识库索引版本解析（D-19：集合 + active 版本）。

检索底座（本地 .npy / Milvus）都要先回答同一个问题：
「某个库当前生效的是哪个版本」。这个口径只在这里实现一次，
两个底座共用，避免改了一处忘了另一处。

版本隔离方式：**每个版本一个物理集合**（sales_kb_v3 / teaching_kb_v1），
与本地实现「每个版本一个索引目录」一一对应。
好处有三个：
- 版本切换天然生效（换集合即换内容，不需要清理旧数据）；
- 回滚到历史版本仍然可用（旧集合还在）；
- 不需要按版本过滤，检索语句保持简单。

逻辑集合名（D-19 冻结的两个：sales_kb / teaching_kb）不变，
物理集合名只是底座内部的实现细节。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from shared.infrastructure.db.models.kb import KbIndexVersion
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 集合名 -> 知识库类型（D-19）
KB_TYPE_BY_COLLECTION: dict[str, str] = {
    "sales_kb": "sales",
    "teaching_kb": "teaching",
}

#: 知识库类型 -> 集合名
COLLECTION_BY_KB_TYPE: dict[str, str] = {
    "sales": "sales_kb",
    "teaching": "teaching_kb",
}


def milvus_collection_name(kb_type: str, version_no: int) -> str:
    """某库某版本的物理集合名（sales_kb_v3 / teaching_kb_v1）。"""
    return f"{COLLECTION_BY_KB_TYPE[kb_type]}_v{int(version_no)}"


def resolve_active_version(session_factory: Any, kb_type: str) -> KbIndexVersion | None:
    """查该库当前生效的版本（每库唯一，查不到返回 None）。

    查库失败不静默：记 ERROR 日志后返回 None，
    调用方据此走「显式空检索」，不退回别的语料。
    """
    try:
        with session_factory() as session:
            statement = (
                select(KbIndexVersion)
                .where(
                    KbIndexVersion.kb_type == kb_type,
                    KbIndexVersion.is_active.is_(True),
                )
                .order_by(KbIndexVersion.version_no.desc())
            )
            return session.scalars(statement).first()
    except Exception as exc:  # noqa: BLE001 - 查库失败要显式降级
        logger.error(
            "event=kb_version_resolve_failed",
            kb_type=kb_type,
            error_type=type(exc).__name__,
        )
        return None


def resolve_version(session_factory: Any, kb_type: str, version_no: int) -> KbIndexVersion | None:
    """查指定库、指定版本号的索引版本记录（查不到返回 None）。

    回滚前校验用：DB 里有一行版本记录，不等于这个版本的索引数据还在。
    """
    try:
        with session_factory() as session:
            statement = (
                select(KbIndexVersion)
                .where(
                    KbIndexVersion.kb_type == kb_type,
                    KbIndexVersion.version_no == int(version_no),
                )
                .order_by(KbIndexVersion.version_no.desc())
            )
            return session.scalars(statement).first()
    except Exception as exc:  # noqa: BLE001 - 查库失败要显式降级
        logger.error(
            "event=kb_version_resolve_failed",
            kb_type=kb_type,
            version_no=version_no,
            error_type=type(exc).__name__,
        )
        return None


def active_version_payload(version: KbIndexVersion) -> dict[str, Any]:
    """生效版本的元信息（后台版本列表 / 概览用）。"""
    return {
        "versionId": version.id,
        "kbType": version.kb_type,
        "versionNo": version.version_no,
        "indexDir": version.index_dir,
        "modelName": version.model_name,
        "dim": version.dim,
        "chunkCount": version.chunk_count,
        "docCount": version.doc_count,
        "buildSeconds": float(version.build_seconds),
        "isActive": bool(version.is_active),
        "builtAt": version.built_at,
    }
