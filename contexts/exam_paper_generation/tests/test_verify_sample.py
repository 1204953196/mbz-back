"""验证课程样例工具使用的调用方字段映射。"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from contexts.exam_paper_generation.verify_sample import check_sample


def response_path(items: list[dict], *, has_next: bool = False) -> Path:
    """提供接口响应快照，让测试无需网络或文件写入。"""
    path = Mock(spec=Path)
    path.read_text.return_value = json.dumps({
        "success": True, "data": {"hasNext": has_next, "items": items},
    })
    return path


def test_full_sample_runs_both_flows():
    # 使用超过 JavaScript 安全整数范围的 ID，模拟上游数字雪花 ID。
    records = [
        {
            "id": 2038618714734256130,
            "title": "元组",
            "courseDocument": "元组是不可变序列。",
            "summary": "元组的不可变性",
        },
        {
            "id": 2038618714734256131,
            "title": "列表",
            "courseDocument": "列表支持修改元素。",
            "summary": " ",
        },
    ]
    assert check_sample(response_path(records)) == (2, 14, 26)


@pytest.mark.parametrize(
    ("records", "has_next", "message"),
    [
        ([], True, "完整课程"),
        ([], False, "不包含课程素材"),
        ([{"id": 1, "summary": "摘要"}], False, "同时包含"),
    ],
)
def test_invalid_source_samples_stop_before_generating(records, has_next, message):
    with pytest.raises(ValueError, match=message):
        check_sample(response_path(records, has_next=has_next))
