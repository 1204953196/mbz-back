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
