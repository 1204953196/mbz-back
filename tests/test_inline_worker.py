"""内联练习 Worker 的环境开关只允许开发环境。"""

from api.main import _inline_worker_enabled


def test_inline_worker_only_in_dev(monkeypatch):
    monkeypatch.delenv("PRACTICE_WORKER_INLINE", raising=False)
    assert _inline_worker_enabled("dev") is True
    assert _inline_worker_enabled("prod") is False
    assert _inline_worker_enabled("test") is False

    monkeypatch.setenv("PRACTICE_WORKER_INLINE", "true")
    assert _inline_worker_enabled("dev") is True
    assert _inline_worker_enabled("prod") is False

    monkeypatch.setenv("PRACTICE_WORKER_INLINE", "false")
    assert _inline_worker_enabled("dev") is False
