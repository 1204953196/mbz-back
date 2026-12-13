"""口令哈希：PBKDF2-HMAC-SHA256（标准库实现，不引第三方依赖）。

存储格式：pbkdf2_sha256@@迭代次数@@盐十六进制@@哈希十六进制
校验用常数时间比较，失败不抛异常只返回 False。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

_ALGORITHM = "pbkdf2_sha256"
_DEFAULT_ITERATIONS = 200_000
_SALT_BYTES = 16


class Pbkdf2PasswordHasher:
    """PBKDF2 口令哈希器。"""

    def __init__(self, *, iterations: int = _DEFAULT_ITERATIONS) -> None:
        self._iterations = int(iterations)

    def hash(self, password: str) -> str:
        if not password:
            raise ValueError("口令不能为空")
        salt = secrets.token_bytes(_SALT_BYTES)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, self._iterations
        )
        return f"{_ALGORITHM}@@{self._iterations}@@{salt.hex()}@@{digest.hex()}".replace("@@", "$")

    def verify(self, password: str, password_hash: str) -> bool:
        if not password or not password_hash:
            return False
        parts = password_hash.split("$")
        if len(parts) != 4 or parts[0] != _ALGORITHM:
            return False
        try:
            iterations = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected = bytes.fromhex(parts[3])
        except ValueError:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(digest, expected)
