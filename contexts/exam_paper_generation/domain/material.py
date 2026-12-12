"""清洗出题素材，并保留围栏内的原始代码。"""

import keyword
import re

# 要求首尾围栏使用相同的标记，避免把普通正文当作代码。
FENCE = re.compile(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n(.*?)^ {0,3}\1[ \t]*$")

# 关键字和常见内置函数不适合作为挖空答案，避免出现 "___(1)___ (x):" 这类题目。
_IGNORED_TOKENS = set(keyword.kwlist) | {
    "print", "len", "range", "str", "int", "float", "list", "dict", "set", "tuple",
    "bool", "open", "input", "sum", "min", "max", "sorted", "enumerate", "zip",
}


def clean(text: str) -> str:
    """移除图片和注释，保留链接文字、段落结构与围栏代码。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 只清洗围栏外的正文，代码中的缩进和换行具有语义。
    parts = FENCE.split(text)
    blocks = list(FENCE.finditer(text))
    # 正则拆分结果按正文、围栏标记、代码正文循环排列。
    output = []
    for i, part in enumerate(parts[::3]):
        part = re.sub(r"<!--.*?-->|!\[[^\]]*\]\([^)]*\)", "", part, flags=re.S)
        output.append(re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", part).strip())
        if i < len(blocks):
            output.append(blocks[i][0])
    return "\n".join(filter(None, output))


def code_blank(text: str) -> tuple[str, str] | None:
    """从符合行数要求的代码块挖一空，返回挖空片段和原始答案。"""
    for match in FENCE.finditer(text):
        code = match[2].rstrip("\n")
        if len(code.splitlines()) < 15 or "___(1)___" in code:
            continue
        # 按源码顺序选取标识符，参考答案直接取被替换的字符；跳过关键字/内置函数。
        for token in re.finditer(r"(?m)^[ \t]*(?:def |class )?([A-Za-z_]\w*)\s*(?=[(=])", code):
            if token[1] in _IGNORED_TOKENS:
                continue
            start, end = token.span(1)
            return code[:start] + "___(1)___" + code[end:], token[1]
    return None
