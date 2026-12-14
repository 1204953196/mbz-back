"""素材清洗与代码挖空的纯函数测试。"""

from contexts.exam_paper_generation.domain.material import code_blank


def _fenced(code: str) -> str:
    return f"```python\n{code}\n```"


def test_code_blank_skips_keywords_and_builtins():
    code = "if (x):\n    pass\n" + "\n".join(["total = 1"] * 14)
    blanked, answer = code_blank(_fenced(code))
    assert answer == "total"
    assert "___(1)___ = 1" in blanked


def test_code_blank_requires_fifteen_lines():
    code = "\n".join(["total = 1"] * 14)
    assert code_blank(_fenced(code)) is None


def test_code_blank_skips_existing_marker():
    code = "___(1)___ = 1\n" + "\n".join(["total = 1"] * 14)
    assert code_blank(_fenced(code)) is None


def test_reject_incomplete_python_and_keep_next_block():
    broken = _fenced("value = (\n" + "item = 2\n" * 14)
    valid = _fenced("total = 1\n" * 15)
    assert code_blank(broken) is None
    assert code_blank(broken + "\n" + valid)[1] == "total"


def test_blank_prefers_a_variable_referenced_in_the_algorithm():
    source = "def arbitrary_name(items):\n    seen = set()\n" + "    seen.add(1)\n" * 13
    code, answer = code_blank(_fenced(source))
    assert answer == "seen"
    assert code.replace("___(1)___", answer) == source.rstrip("\n")
