"""后台默认管理员口令口径。

默认账号 admin / 默认口令 123123 是交付口径（登录页也按它提示）：
播种脚本没拿到 ADMIN_PASSWORD 环境变量时必须落到默认口令，
不能退回随机生成，否则换台机器重新播种就登不进去。
"""

from __future__ import annotations

from contexts.admin_console.domain.constants import (
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
)
from scripts.seed_admin import resolve_password


def test_default_account_and_password_are_fixed():
    """默认账号与默认口令就是交付约定的那一组。"""
    assert DEFAULT_ADMIN_USERNAME == "admin"
    assert DEFAULT_ADMIN_PASSWORD == "123123"


def test_password_falls_back_to_default_without_env():
    """没有环境变量时用默认口令。"""
    assert resolve_password(None) == DEFAULT_ADMIN_PASSWORD
    assert resolve_password("") == DEFAULT_ADMIN_PASSWORD
    assert resolve_password("   ") == DEFAULT_ADMIN_PASSWORD


def test_env_password_overrides_default():
    """给了环境变量就用环境变量（生产覆盖默认口令的口径）。"""
    assert resolve_password("s3cret-from-env") == "s3cret-from-env"
