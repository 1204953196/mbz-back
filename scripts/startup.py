"""容器启动入口：迁移 -> 种子数据 -> uvicorn。

由 Dockerfile 的 CMD 调用，也可手动跑：

    python -m scripts.startup

设计要点：
- 迁移走 Alembic（组长唯一 DDL 出口），不依赖 create_all；
- 种子数据幂等（按主键覆盖），可重复执行；
- 用 Python 入口而不是 shell 脚本，避免 Windows 开发机上的 CRLF 换行
  导致容器内 `#!/bin/sh` 脚本报 "not found"。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _log(message: str) -> None:
    print(f"[startup] {message}", flush=True)


def run_migrations() -> None:
    """执行 alembic upgrade head（生产与本地一致）。"""
    from alembic.config import Config

    from alembic import command

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    config.set_main_option("prepend_sys_path", str(ROOT))
    _log("执行数据库迁移 alembic upgrade head ...")
    command.upgrade(config, "head")
    _log("迁移完成")


def run_seed() -> None:
    """写入种子数据（幂等）。"""
    from scripts.seed_data import main as seed_main

    _log("写入种子数据 ...")
    exit_code = seed_main([])
    if exit_code != 0:
        raise RuntimeError(f"种子数据脚本退出码异常：{exit_code}")
    _log("种子数据完成")


def run_server() -> None:
    """前台启动 uvicorn（容器主进程）。"""
    import uvicorn

    from shared.infrastructure.config import get_settings

    settings = get_settings()
    _log(f"启动 uvicorn {settings.host}:{settings.port}")
    uvicorn.run(
        "api.main:app",
        host=settings.host,
        port=settings.port,
        log_level="debug" if settings.debug else "info",
    )


def main() -> int:
    os.chdir(ROOT)

    from shared.infrastructure.config import get_settings

    settings = get_settings()
    # 只打印脱敏连接串，不打印含口令的完整 URL
    _log(
        f"env={settings.app_env} db=mysql llm={settings.llm_provider} "
        f"url={settings.safe_database_url}"
    )

    run_migrations()

    seed_flag = os.getenv("SEED_ON_STARTUP", "true").strip().lower()
    if seed_flag in {"1", "true", "yes", "on"}:
        run_seed()

    run_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
