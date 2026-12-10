"""部署资产单测：Dockerfile / compose / nginx / CI / 环境模板的防漂移守卫。

这些文件是组长的 D5、D8、D9 交付物，配置错了不会报错、只会在部署时炸，
所以用单测把关键装配关系钉住（防止改了 compose 却忘了改文档之类）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    path = ROOT / relative
    assert path.exists(), f"缺少交付物：{relative}"
    return path.read_text(encoding="utf-8")


# --- Dockerfile ---
def test_dockerfile_entrypoint_and_non_root():
    text = _read("Dockerfile")
    assert 'CMD ["python", "-m", "scripts.startup"]' in text
    assert "USER appuser" in text
    assert "HEALTHCHECK" in text
    # 依赖层先于代码层，保证改代码不重装依赖
    assert text.index("COPY requirements.txt") < text.index("COPY . .")


def test_dockerfile_installs_runtime_requirements_only():
    text = _read("Dockerfile")
    assert "pip install --no-cache-dir -r requirements.txt" in text
    assert "requirements-dev" not in text


# --- docker-compose（MySQL 本机原生部署，不进容器）---
def test_compose_has_api_and_nginx_only():
    """MySQL 是本机原生服务，compose 里不得再有 mysql 服务与数据卷。"""
    text = _read("docker-compose.yml")
    assert "api:" in text
    assert "nginx:" in text
    assert "image: nginx:1.27-alpine" in text
    assert "image: mysql:8.0" not in text
    assert "container_name: mbz-mysql" not in text
    assert "mysql-data" not in text


def test_compose_api_points_at_host_mysql():
    """容器内连宿主机上的原生 MySQL（host.docker.internal），不是 compose 服务名。"""
    text = _read("docker-compose.yml")
    assert "mysql+pymysql://" in text
    assert "@host.docker.internal:" in text
    assert "@mysql:3306/" not in text
    assert "host.docker.internal:host-gateway" in text


def test_startup_waits_for_local_mysql_before_migrating():
    """compose 不再编排 MySQL，等待就绪的责任落到启动脚本自己身上。"""
    text = _read("scripts/startup.py")
    assert "wait_for_database" in text
    main_body = text.split("def main(", 1)[1]
    assert main_body.index("wait_for_database()") < main_body.index("run_migrations()")


def test_compose_wires_startup_and_llm_env():
    text = _read("docker-compose.yml")
    assert "SEED_ON_STARTUP" in text
    assert "LLM_PROVIDER" in text
    assert "DEEPSEEK_API_KEY" in text


# --- nginx ---
def test_nginx_proxies_api_and_disables_buffering():
    text = _read("nginx.conf")
    assert "location /api/" in text
    assert "proxy_pass" in text
    # SSE 流式输出必须关闭缓冲
    assert "proxy_buffering" in text and "off" in text


def test_nginx_has_spa_fallback():
    text = _read("nginx.conf")
    assert "try_files $uri $uri/ /index.html;" in text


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


# --- CI ---
def test_ci_workflow_gates_pull_requests():
    text = _read(".github/workflows/ci.yml")
    assert "pull_request" in text
    assert "lint-imports" in text
    assert "pytest" in text
    assert "requirements-dev.txt" in text


# --- 容器启动编排 ---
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
