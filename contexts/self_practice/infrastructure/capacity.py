"""同一 MySQL 实例内的练习模型并发配额。独立连接避免占满业务连接池。"""

from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
from os import getenv
from time import monotonic, sleep

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from shared.common.exception.base import ConflictException


@lru_cache(maxsize=4)
def _connections(url):
    # GET_LOCK 属于物理连接。关闭独立连接即使异常也不会把持锁连接交回业务池。
    return create_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")


@contextmanager
def permit(bind, stage, timeout=5.0):
    """按数据库及业务分池，出题和复核共用上限，判题独立预留。"""
    lane = "grade" if stage == "grade" else "generate"
    size = int(getenv(f"MBZ_PRACTICE_{lane.upper()}_LIMIT", "0"))
    if not size or bind is None:
        yield
        return
    if not 1 <= size <= 64 or bind.dialect.name != "mysql":
        raise ConflictException("模型容量配置无效")
    namespace = sha256(bind.url.database.encode()).hexdigest()[:16]
    deadline = monotonic() + timeout
    try:
        with _connections(bind.url).connect() as conn:
            while True:
                for i in range(size):
                    name = f"mbz:practice:{namespace}:{lane}:{i}"
                    if conn.scalar(text("SELECT GET_LOCK(:name,0)"), {"name": name}) == 1:
                        try:
                            yield
                        finally:
                            conn.scalar(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                        return
                if monotonic() >= deadline:
                    raise ConflictException("模型并发已满，请稍后重试")
                sleep(0.1)
    except SQLAlchemyError as error:
        raise ConflictException("模型容量服务暂不可用，请稍后重试") from error
