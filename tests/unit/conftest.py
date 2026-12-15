"""单元测试中的模拟请求不应写入开发环境的 DeepSeek 调用记录。"""

import pytest


@pytest.fixture(autouse=True)
def _isolate_deepseek_usage(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_USAGE_FILE", str(tmp_path / "calls"))
