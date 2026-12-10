"""容器启动编排（scripts/startup.py）单测：等库重试逻辑。

背景：MySQL 改为本机原生服务部署，compose 不再提供 mysql 服务与 healthcheck 排序，
启动脚本必须自己等库就绪，否则第一次迁移就会因连不上库而失败。
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError

from scripts import startup


class _FakeConn:
    """最小可用的连接上下文（execute 不返回真实结果集）。"""

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, *_args, **_kwargs):
        return None


def _broken_engine(*_args, **_kwargs):
    class _Engine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    return _Engine()


def test_wait_for_database_returns_when_ready(monkeypatch):
    """库可连时直接返回，不做任何等待。"""
    calls = {"n": 0}

    class _Engine:
        def connect(self):
            calls["n"] += 1
            return _FakeConn()

    monkeypatch.setattr("shared.infrastructure.db.session.get_engine", lambda *a, **k: _Engine())
    startup.wait_for_database(timeout_seconds=5, interval_seconds=0)
    assert calls["n"] == 1


def test_wait_for_database_retries_until_ready(monkeypatch):
    """前两次连不上要重试，连上后才返回。"""
    calls = {"n": 0}

    class _Engine:
        def connect(self):
            calls["n"] += 1
            if calls["n"] < 3:
                raise OperationalError("SELECT 1", {}, Exception("connection refused"))
            return _FakeConn()

    monkeypatch.setattr("shared.infrastructure.db.session.get_engine", lambda *a, **k: _Engine())
    monkeypatch.setattr("time.sleep", lambda *_a, **_k: None)
    startup.wait_for_database(timeout_seconds=30, interval_seconds=0)
    assert calls["n"] == 3


def test_wait_for_database_raises_after_timeout(monkeypatch):
    """一直连不上时按上限超时抛错，不无限重试。"""
    monkeypatch.setattr("shared.infrastructure.db.session.get_engine", _broken_engine)
    monkeypatch.setattr("time.sleep", lambda *_a, **_k: None)
    with pytest.raises(RuntimeError, match="超时"):
        startup.wait_for_database(timeout_seconds=0, interval_seconds=0)
