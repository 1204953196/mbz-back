"""登录令牌（进程内）。

令牌只存在内存里，重启即失效；口令本身永远不落明文，只存哈希。
"""

from __future__ import annotations

import secrets
import threading
from datetime import datetime, timedelta

from shared.common.util.date_util import utcnow


class InMemoryTokenStore:
    """令牌表：token -> (admin_id, 过期时间)。"""

    def __init__(self) -> None:
        self._tokens: dict[str, tuple[str, datetime]] = {}
        self._lock = threading.Lock()

    def issue(self, admin_id: str, *, ttl_seconds: int) -> tuple[str, datetime]:
        token = secrets.token_urlsafe(32)
        expires_at = utcnow() + timedelta(seconds=int(ttl_seconds))
        with self._lock:
            self._tokens[token] = (admin_id, expires_at)
        return token, expires_at

    def resolve(self, token: str) -> str | None:
        if not token:
            return None
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None:
                return None
            admin_id, expires_at = entry
            if expires_at <= utcnow():
                self._tokens.pop(token, None)
                return None
            return admin_id

    def revoke(self, token: str) -> None:
        with self._lock:
            self._tokens.pop(token, None)
