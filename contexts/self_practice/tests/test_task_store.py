"""任务存储的纯函数测试（不连数据库）。"""

from uuid import uuid4

from contexts.self_practice.infrastructure.task_store import PracticeTasks, digest
from shared.common.util.id_util import is_valid_id


def test_practice_id_matches_frozen_format():
    practice_id = PracticeTasks.practice_id({"id": str(uuid4())})
    assert practice_id.startswith("pr_")
    assert is_valid_id(practice_id, "pr")


def test_digest_is_order_independent_and_value_sensitive():
    assert digest({"a": 1, "b": 2}) == digest({"b": 2, "a": 1})
    assert digest({"a": 1}) != digest({"a": 2})
