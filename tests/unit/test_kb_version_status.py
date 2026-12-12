"""索引版本可用性校验（回滚前校验）的单元测试。

背景：底座切到向量库之后，历史版本可能「有 DB 记录、没有物理数据」——
老版本是本地 .npy 建的，向量库里从来没有对应集合；
容器重建也会把本地索引目录一起带走。
回滚到这种版本只会让检索变成空结果，所以切换前必须显式校验。

红线：测试不依赖网络、不依赖真实向量库、不依赖真实模型。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from shared.infrastructure.retrieval.kb_index import KbIndexStore
from shared.infrastructure.retrieval.kb_versions import resolve_version


class _FakeSession:
    def __init__(self, version: Any) -> None:
        self._version = version

    def __enter__(self) -> _FakeSession:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def scalars(self, statement: Any) -> _FakeSession:
        return self

    def first(self) -> Any:
        return self._version


class _FakeFactory:
    def __init__(self, version: Any) -> None:
        self._version = version

    def __call__(self) -> _FakeSession:
        return _FakeSession(self._version)


def _version(index_dir: Path, version_no: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id="kbi_000000000001",
        kb_type="sales",
        version_no=version_no,
        index_dir=str(index_dir),
        model_name="fake-embedder",
        dim=4,
        chunk_count=1,
        doc_count=1,
        build_seconds=0.5,
        is_active=True,
        built_at=None,
    )


def _write_manifest(index_dir: Path, payload: Any) -> None:
    index_dir.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        (index_dir / "manifest.json").write_text(payload, encoding="utf-8")
        return
    (index_dir / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_local_version_status_ready(tmp_path: Path):
    """索引目录和 manifest 都在 -> 可用。"""
    index_dir = tmp_path / "1"
    _write_manifest(index_dir, {"model": "fake-embedder", "dim": 4, "chunkCount": 7})
    store = KbIndexStore(session_factory=_FakeFactory(_version(index_dir)), index_root=tmp_path)

    status = store.version_index_status("sales", 1)

    assert status["available"] is True
    assert status["reason"] is None
    assert status["versionNo"] == 1
    assert status["chunkCount"] == 7


def test_local_version_status_missing_directory(tmp_path: Path):
    """索引目录没了（容器重建 / 目录被清）-> 明确不可用。"""
    store = KbIndexStore(
        session_factory=_FakeFactory(_version(tmp_path / "missing")), index_root=tmp_path
    )

    status = store.version_index_status("sales", 1)

    assert status["available"] is False
    assert status["reason"] == "index_missing"
    assert status["chunkCount"] == 0


def test_local_version_status_empty_index(tmp_path: Path):
    """manifest 在但一个切片都没有 -> 切过去也是查不到，算不可用。"""
    index_dir = tmp_path / "1"
    _write_manifest(index_dir, {"model": "fake-embedder", "dim": 4, "chunkCount": 0})
    store = KbIndexStore(session_factory=_FakeFactory(_version(index_dir)), index_root=tmp_path)

    status = store.version_index_status("sales", 1)

    assert status["available"] is False
    assert status["reason"] == "index_empty"


def test_local_version_status_unreadable_manifest(tmp_path: Path):
    """manifest 损坏 -> 明确不可用（不假装成功）。"""
    index_dir = tmp_path / "1"
    _write_manifest(index_dir, "{ not json")
    store = KbIndexStore(session_factory=_FakeFactory(_version(index_dir)), index_root=tmp_path)

    status = store.version_index_status("sales", 1)

    assert status["available"] is False
    assert status["reason"] == "index_unreadable"


def test_local_version_status_without_version_row(tmp_path: Path):
    """DB 里没有这个版本的记录 -> 不可用。"""
    store = KbIndexStore(session_factory=_FakeFactory(None), index_root=tmp_path)

    status = store.version_index_status("sales", 9)

    assert status["available"] is False
    assert status["reason"] == "version_not_found"
    assert status["versionNo"] == 9


def test_resolve_version_returns_none_when_query_fails():
    """查库失败不抛异常（调用方据此显式拒绝切换）。"""

    class _BrokenSession:
        def __enter__(self):
            return self

        def __exit__(self, *exc: object) -> bool:
            return False

        def scalars(self, statement: Any) -> Any:
            raise RuntimeError("数据库连不上")

    assert resolve_version(lambda: _BrokenSession(), "sales", 1) is None
