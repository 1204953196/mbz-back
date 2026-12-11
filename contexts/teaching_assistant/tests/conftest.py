"""复用根 tests/conftest.py 的 MySQL 夹具（真实 MySQL 8，不用 SQLite）。

pytest 只会从测试文件的祖先目录加载 conftest；根 `tests/conftest.py` 不在
`contexts/teaching_assistant/tests` 的祖先链上，所以这里显式导入夹具。
"""

from tests.conftest import db_session, engine, test_database_url  # noqa: F401
