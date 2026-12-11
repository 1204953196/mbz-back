"""学情归因 TTL 缓存测试。"""

from __future__ import annotations

from contexts.learning_analytics.infrastructure.cache import ReasonCache


def test_cache_expires_after_ttl() -> None:
    """超过 TTL 后旧建议必须失效。"""
    now = [0.0]
    cache = ReasonCache(ttl=10, clock=lambda: now[0])
    cache.put("cha-a", "旧建议")

    now[0] = 9.9
    assert cache.get("cha-a") == "旧建议"

    now[0] = 10.0
    assert cache.get("cha-a") is None


def test_cache_evicts_least_recently_used_item() -> None:
    """容量满时淘汰最久未使用项，避免内存无限增长。"""
    cache = ReasonCache(ttl=60, max_size=2, clock=lambda: 0.0)
    cache.put("a", "建议 A")
    cache.put("b", "建议 B")

    # 访问 a 后，b 变成最久未使用项。
    assert cache.get("a") == "建议 A"
    cache.put("c", "建议 C")

    assert cache.get("a") == "建议 A"
    assert cache.get("b") is None
    assert cache.get("c") == "建议 C"
