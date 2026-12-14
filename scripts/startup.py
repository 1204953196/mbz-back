"""本地启动入口：迁移 -> 种子数据 -> uvicorn（开发环境内含练习 Worker）。

一条命令把本地环境拉起来：

    python -m scripts.startup

设计要点：
- 迁移走 Alembic（组长唯一 DDL 出口），不依赖 create_all；
- 种子数据幂等（按主键覆盖），可重复执行；
- 练习出题是异步任务；开发环境下 API 会在进程内自动启动练习 Worker，
  无需额外开第二个终端。需要独立 Worker 时设置 PRACTICE_WORKER_INLINE=false；
- 用 Python 入口而不是 shell 脚本，避免 Windows 开发机上的 CRLF 换行问题。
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


def wait_for_database(timeout_seconds: int = 60, interval_seconds: float = 2.0) -> None:
    """等待本机 MySQL 可连接（带上限）。

    MySQL 是本机原生服务，启动时可能还没就绪，这里做有上限的等待，避免第一次迁移就失败。
    """
    import time

    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from shared.infrastructure.db.session import get_engine

    deadline = time.monotonic() + timeout_seconds
    attempt = 0
    while True:
        attempt += 1
        try:
            with get_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            _log(f"数据库已就绪（第 {attempt} 次探测）")
            return
        except OperationalError as exc:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"等待数据库连接超时（{timeout_seconds}s）：{exc}") from exc
            _log(f"数据库尚未就绪（第 {attempt} 次探测），{interval_seconds}s 后重试")
            time.sleep(interval_seconds)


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

    wait_for_database()
    run_migrations()

    seed_flag = os.getenv("SEED_ON_STARTUP", "true").strip().lower()
    if seed_flag in {"1", "true", "yes", "on"}:
        run_seed()

    run_server()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
