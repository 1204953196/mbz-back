"""每次发起上游请求前持久化一个字节。文件长度即累计的请求次数。"""

import os
from pathlib import Path

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import MAX_DEEPSEEK_CALLS


class DeepSeekBudgetExhausted(LLMUnavailableException):
    """当前配置的累计请求上限已达到。"""


def reserve_deepseek_call(path: Path, limit: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a+b", buffering=0) as ledger:
            # 两种锁都由操作系统在句柄关闭或进程退出时释放。
            if os.name == "nt":
                import msvcrt

                ledger.seek(0)
                msvcrt.locking(ledger.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(ledger.fileno(), fcntl.LOCK_EX)
            if ledger.seek(0, os.SEEK_END) >= min(limit, MAX_DEEPSEEK_CALLS):
                raise DeepSeekBudgetExhausted("DeepSeek 调用额度已用完")
            if ledger.write(b"+") != 1:
                raise OSError("未能持久化调用次数")
            os.fsync(ledger.fileno())
    except OSError as exc:
        raise LLMUnavailableException("无法记录 DeepSeek 调用次数，已暂停模型请求") from exc
