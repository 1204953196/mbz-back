"""公共工具函数单测（id / date / json / string）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shared.common.util.date_util import (
    CHINA_TZ,
    china_date_str,
    china_today_end_utc,
    china_today_start_utc,
    from_iso,
    to_iso,
    to_iso_utc,
    utcnow,
)
from shared.common.util.id_util import (
    ID_PREFIXES,
    external_id,
    is_external_id,
    is_valid_id,
    new_id,
    new_practice_id,
)
from shared.common.util.json_util import safe_dumps, safe_loads, try_parse_json
from shared.common.util.string_util import (
    contains_any,
    is_blank,
    mask_phone,
    mask_wechat,
    normalize_whitespace,
    truncate,
)


# --- id_util ---
def test_new_id_shape():
    """ID 格式：{prefix}_{uuid4().hex[:12]}。"""
    value = new_id("pr")
    prefix, _, tail = value.partition("_")
    assert prefix == "pr"
    assert len(tail) == 12
    int(tail, 16)


def test_new_id_is_unique():
    assert len({new_practice_id() for _ in range(200)}) == 200


def test_new_id_requires_prefix():
    with pytest.raises(ValueError):
        new_id("")


def test_is_valid_id():
    assert is_valid_id("pr_0123456789ab", "pr")
    assert not is_valid_id("pr_0123456789ab", "q")
    assert not is_valid_id("pr_short")
    assert not is_valid_id("no_underscore")
    assert not is_valid_id(None)


def test_id_prefix_table_matches_contract():
    """02 文档 §2.2 自建 ID 前缀表（9 个业务 + 7 个后台，D-18）。"""
    assert set(ID_PREFIXES) == {
        "pr", "q", "qp", "ans", "msg", "conv", "lead", "doc", "chunk",
        "kbd", "kbc", "kbi", "kbs", "kbt", "adm", "aud",
    }


def test_new_id_rejects_external_prefixes():
    """D-14：外部透传 ID 不由本系统生成。"""
    for prefix in ("stu", "cou", "cha", "vid"):
        with pytest.raises(ValueError):
            new_id(prefix)


def test_external_id_keeps_snowflake_precision():
    """D-14 JS 精度红线：19 位雪花 ID 必须字符串化，不能丢精度。"""
    assert external_id(2038618714734256130) == "2038618714734256130"
    assert external_id("2038618714734256130") == "2038618714734256130"
    assert external_id(None) == ""


def test_external_id_detection():
    assert is_external_id("2038618714734256130")
    assert is_external_id("1947866074820304898")
    assert not is_external_id("pr_0123456789ab")


# --- date_util ---
def test_china_today_start_utc_boundary():
    """中国时区 00:00 == UTC 前一日 16:00。"""
    moment = datetime(2026, 12, 10, 0, 30, tzinfo=CHINA_TZ)
    start = china_today_start_utc(moment)
    assert start == datetime(2026, 12, 9, 16, 0, 0)
    assert start.tzinfo is None


def test_china_today_start_utc_just_before_midnight():
    """12-09 23:59:59+08:00 仍属于 12-09 自然日 -> UTC 起点为 12-08 16:00。"""
    moment = datetime(2026, 12, 9, 23, 59, 59, tzinfo=CHINA_TZ)
    assert china_today_start_utc(moment) == datetime(2026, 12, 8, 16, 0, 0)


def test_china_today_start_utc_just_after_midnight():
    moment = datetime(2026, 12, 10, 0, 0, 1, tzinfo=CHINA_TZ)
    assert china_today_start_utc(moment) == datetime(2026, 12, 9, 16, 0, 0)


def test_china_today_start_utc_accepts_utc_input():
    utc_moment = datetime(2026, 12, 9, 20, 0, tzinfo=UTC)
    assert china_today_start_utc(utc_moment) == datetime(2026, 12, 9, 16, 0, 0)


def test_china_today_end_utc_is_next_day():
    moment = datetime(2026, 12, 10, 10, 0, tzinfo=CHINA_TZ)
    assert china_today_end_utc(moment) == datetime(2026, 12, 10, 16, 0, 0)
    assert china_today_end_utc(moment) - china_today_start_utc(moment) == timedelta(days=1)


def test_utcnow_is_naive_utc():
    value = utcnow()
    assert value.tzinfo is None


def test_iso_roundtrip():
    moment = datetime(2026, 12, 10, 12, 13, 35, tzinfo=CHINA_TZ)
    assert to_iso(moment) == "2026-12-10T12:13:35+08:00"
    assert from_iso(to_iso(moment)) == datetime(2026, 12, 10, 4, 13, 35)


def test_to_iso_utc():
    moment = datetime(2026, 12, 10, 12, 13, 35, tzinfo=CHINA_TZ)
    assert to_iso_utc(moment).startswith("2026-12-10T04:13:35")


def test_china_date_str():
    assert china_date_str(datetime(2026, 12, 10, 1, 0, tzinfo=CHINA_TZ)) == "2026-12-10"


# --- json_util ---
def test_try_parse_json_plain():
    assert try_parse_json('{"a": 1}') == {"a": 1}


def test_try_parse_json_markdown_fenced():
    fenced = chr(96) * 3 + "json" + chr(10) + '{"a": 1}' + chr(10) + chr(96) * 3
    assert try_parse_json(fenced) == {"a": 1}


def test_try_parse_json_invalid_returns_none():
    assert try_parse_json("not json") is None
    assert try_parse_json("") is None
    assert try_parse_json(None) is None


def test_safe_helpers():
    assert safe_dumps({"a": 1}) == '{"a": 1}'
    assert safe_loads("bad", default={}) == {}
    assert safe_loads(None, default="x") == "x"


# --- string_util ---
def test_is_blank():
    assert is_blank(None)
    assert is_blank("")
    assert is_blank("   ")
    assert not is_blank("x")


def test_normalize_whitespace():
    assert normalize_whitespace("  a \n b  ") == "a b"
    assert normalize_whitespace(None) == ""


def test_truncate():
    assert truncate("abcdef", 4) == "a..."
    assert truncate("abc", 10) == "abc"
    assert truncate(None, 3) == ""


def test_mask_phone():
    assert mask_phone("13812345678") == "138****5678"
    assert mask_phone(None) == ""


def test_mask_wechat():
    assert mask_wechat("wxid_abc01") == "wx***01"
    assert mask_wechat("ab") == "**"
    assert mask_wechat("abc") == "a**"
    assert mask_wechat(None) == ""
    assert mask_wechat("   ") == ""


def test_contains_any():
    assert contains_any("我想学 Go", ["go", "python"])
    assert not contains_any("我想学 Go", ["java"])
    assert not contains_any(None, ["go"])
