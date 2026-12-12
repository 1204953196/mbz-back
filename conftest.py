"""仓库根夹具：把全仓测试统一指向**隔离测试库**。

为什么需要这一层
----------------
pytest 只从测试文件的祖先目录加载 conftest。根目录的 `tests/conftest.py`
不是 `contexts/*/tests/` 的祖先，所以各域要么自己建夹具，要么像
`contexts/sales_assistant/tests/conftest.py` 那样显式 import `tests.conftest`。
结果：调用方不设 `TEST_DATABASE_URL` 时，`learning_analytics` 的仓储测试
会直接 pytest.fail —— 文档里写的 `pytest -q` 跑不通。

这里在根目录补一层，把测试库连接串统一写进环境变量：
- `DATABASE_URL`：所有测试都不碰开发库，一律连 mbz_test；
- `TEST_DATABASE_URL`：供各域自建夹具直接取用，不必每个域都要求调用方手工设置。

取值优先级与 `tests/conftest.py` 的 `_derive_test_url()` 完全一致
（TEST_DATABASE_URL > DATABASE_URL 同库改名 > 默认值），不另立口径。
"""

from __future__ import annotations

import os

#: 执行导入即生效：tests/conftest.py 的模块体已经把 DATABASE_URL 指到测试库。
from tests.conftest import _derive_test_url  # noqa: F401

#: 各域自建夹具（如 learning_analytics）读的变量：没显式给就沿用同一口径。
os.environ.setdefault("TEST_DATABASE_URL", _derive_test_url())
