"""为独立营销助手运行一个回环地址上的 MySQL 8 子进程，复用本机已安装的服务端程序。"""

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

import pymysql
from sqlalchemy.engine import URL


def local_mysql_home(project: Path) -> Path:
    """优先复用仓库中的演示库，权限不足时使用当前账户的数据目录。"""
    home = project / ".sales-local"
    try:
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=home):
            pass
    except PermissionError:
        profile = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        project_id = sha256(os.fsencode(project.resolve())).hexdigest()[:16]
        fallback = profile / "mbz-sales" / project_id
        print(f"当前账户无法写入 {home}，演示数据库将使用 {fallback}。", flush=True)
        return fallback
    return home


@contextmanager
def private_mysql(home: Path, *, database: str = "mbz_sales_demo"):
    if database not in {"mbz_sales_demo", "mbz_test"}:
        raise ValueError("仅支持营销演示库或独立测试库")
    binary = shutil.which("mysqld")
    if not binary:
        raise SystemExit("未找到 mysqld。请安装 MySQL 8 并把 bin 加入 PATH，或使用 --existing-mysql。")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = home / "mysql"
    log = home / "mysql.log"
    if not data.exists():
        print("首次启动正在初始化独立 MySQL 8 数据目录…", flush=True)
        with tempfile.TemporaryDirectory(dir=home) as temp:
            fresh = Path(temp) / "data"
            result = subprocess.run([binary, "--no-defaults", "--initialize", f"--datadir={fresh}",
                                     f"--log-error={log}"], check=False)
            if result.returncode:
                raise SystemExit(f"MySQL 初始化失败，请查看 {log}")
            fresh.rename(data)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # 每次启动只在本实例轮换随机口令。初始化脚本仅在服务就绪前存在。
    root_key, app_key = secrets.token_hex(24), secrets.token_hex(24)
    with tempfile.NamedTemporaryFile("w", dir=data, suffix=".sql", delete=False, encoding="ascii") as init:
        init.write(f"ALTER USER 'root'@'localhost' IDENTIFIED BY '{root_key}';\n"
                   f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4;\n"
                   f"CREATE USER IF NOT EXISTS 'sales_app'@'localhost' IDENTIFIED BY '{app_key}';\n"
                   f"ALTER USER 'sales_app'@'localhost' IDENTIFIED BY '{app_key}';\n"
                   f"GRANT ALL ON `{database}`.* TO 'sales_app'@'localhost';\n")
    output = (home / "server.log").open("ab")
    proc = None
    ready = False
    try:
        proc = subprocess.Popen([
            binary, "--no-defaults", "--datadir=./mysql", "--console", f"--init-file={Path(init.name).name}",
            "--bind-address=127.0.0.1", f"--port={port}", "--mysqlx=OFF", "--skip-log-bin",
            "--innodb-buffer-pool-size=64M",
        ], cwd=home, stdout=output, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with pymysql.connect(host="127.0.0.1", port=port, user="sales_app", password=app_key,
                                     database=database, connect_timeout=1):
                    ready = True
                    break
            except pymysql.MySQLError:
                time.sleep(0.25)
        if not ready:
            raise SystemExit(f"独立 MySQL 未就绪。请确认没有重复启动，然后查看 {home / 'server.log'}")
        os.unlink(init.name)
        yield URL.create("mysql+pymysql", "sales_app", app_key, "127.0.0.1", port,
                         database, query={"charset": "utf8mb4"})
    finally:
        output.close()
        Path(init.name).unlink(missing_ok=True)
        if proc is not None and proc.poll() is None:
            if ready:
                try:
                    with pymysql.connect(host="127.0.0.1", port=port, user="root", password=root_key,
                                         connect_timeout=2) as conn, conn.cursor() as cursor:
                        cursor.execute("SHUTDOWN")
                except pymysql.MySQLError:
                    pass  # MySQL may close this connection as soon as shutdown begins.
            else:
                proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
