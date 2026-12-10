"""工程资产单测：环境模板 / 依赖 / 启动编排的防漂移守卫。

CI/CD 与容器化交付本期已下线（GitHub Actions、Dockerfile、compose、nginx 全部移除），
这里只保留仍然生效的工程资产守卫：环境变量模板、依赖文件、启动脚本、Alembic 配置。
配置错了不会报错、只会在跑起来时炸，所以用单测把关键装配关系钉住。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    path = ROOT / relative
    assert path.exists(), f"缺少交付物：{relative}"
    return path.read_text(encoding="utf-8")


# --- 环境变量模板 ---
def test_env_example_has_required_keys():
    text = _read(".env.example")
    for key in (
        "DATABASE_URL=",
        "LLM_PROVIDER=",
        "DEEPSEEK_API_KEY=",
        "CORS_ORIGINS=",
        "SEED_ON_STARTUP=",
    ):
        assert key in text


def test_env_example_commits_no_real_secret():
    """模板里的密钥必须是空值，真实密钥只走环境变量。"""
    text = _read(".env.example")
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("DEEPSEEK_API_KEY="):
            value = line.split("=", 1)[1].strip()
            assert value == "", "模板中不得写入真实密钥"


# --- 依赖 ---
def test_requirements_include_mysql_driver():
    text = _read("requirements.txt")
    assert "pymysql" in text
    # 运行依赖文件不应再反向 include 开发依赖（避免循环 include）
    assert "-r requirements-dev.txt" not in text


def test_requirements_dev_includes_runtime():
    text = _read("requirements-dev.txt")
    assert "-r requirements.txt" in text
    assert "import-linter" in text
    assert "pytest" in text


# --- 启动编排 ---
def test_startup_script_runs_migrations_then_server():
    text = _read("scripts/startup.py")
    assert "command.upgrade" in text
    # 自身不得递归调用
    assert "from scripts.startup" not in text
    assert "import scripts.startup" not in text
    assert "def main(" in text
    assert text.index("run_migrations()") < text.index("run_server()")


def test_startup_seed_is_optional_by_env():
    text = _read("scripts/startup.py")
    assert "SEED_ON_STARTUP" in text


# --- LLM 适配器生命周期 ---
def test_deepseek_adapter_is_cached_per_process():
    """真实 LLM 适配器必须复用连接池，否则请求数一涨就耗尽文件句柄。"""
    from shared.infrastructure.llm import factory
    from shared.infrastructure.llm.deepseek import DeepSeekAdapter

    factory.close_llm_cache()
    try:
        first = factory.get_llm(factory.get_settings(), provider="deepseek")
        second = factory.get_llm(factory.get_settings(), provider="deepseek")
        assert isinstance(first, DeepSeekAdapter)
        assert first is not second, "显式传参应返回新实例（测试隔离）"

        cached_first = factory._cached_deepseek_adapter("m", "http://x", 1.0)
        cached_second = factory._cached_deepseek_adapter("m", "http://x", 1.0)
        assert cached_first is cached_second
    finally:
        factory.close_llm_cache()


def test_fake_adapter_is_not_cached():
    """Fake 不做进程级缓存，避免各次调用/测试之间互相污染。"""
    from shared.infrastructure.llm.factory import get_llm
    from shared.infrastructure.llm.fake import FakeLLMAdapter

    first = get_llm(provider="fake")
    second = get_llm(provider="fake")
    assert isinstance(first, FakeLLMAdapter)
    assert first is not second


def test_unknown_provider_raises():
    from shared.infrastructure.llm.factory import get_llm

    with pytest.raises(ValueError):
        get_llm(provider="nope")


# --- Alembic ---
def test_alembic_env_escapes_percent_in_url():
    """ConfigParser 把 % 当插值语法，密码含 % 时迁移会崩。"""
    text = _read("alembic/env.py")
    assert 'replace("%", "%%")' in text
