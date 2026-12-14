"""清洗出题素材，并保留围栏内的原始代码。"""

import ast
import keyword
import re
from bisect import bisect_left

# 要求首尾围栏使用相同的标记，避免把普通正文当作代码。
FENCE = re.compile(r"(?ms)^ {0,3}(`{3,}|~{3,})[^\n]*\n(.*?)^ {0,3}\1[ \t]*$")

# 关键字和常见内置函数不适合作为挖空答案，避免出现 "___(1)___ (x):" 这类题目。
_IGNORED_TOKENS = set(keyword.kwlist) | {
    "print",
    "len",
    "range",
    "str",
    "int",
    "float",
    "list",
    "dict",
    "set",
    "tuple",
    "bool",
    "open",
    "input",
    "sum",
    "min",
    "max",
    "sorted",
    "enumerate",
    "zip",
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
        if len(code.splitlines()) < 15 or re.search(r"___\(\d+\)___", code):
            continue
        language = match[0].split("\n", 1)[0].strip().removeprefix(match[1]).strip().casefold()
        last_read = {}
        if language in ("python", "python3", "py"):
            # 仅解析显式标注的 Python 块，不执行课件代码。
            try:
                tree = ast.parse(code)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                        last_read[node.id] = max(node.lineno, last_read.get(node.id, 0))
            except (SyntaxError, ValueError, RecursionError):
                continue
        # 优先挖掉在后续逻辑中实际读取的赋值目标，避免要求学生猜测任意函数名。
        candidates = list(re.finditer(r"(?m)^[ \t]*(?:def |class )?([A-Za-z_]\w*)\s*(?=[(=])", code))

        # 优先保留后文存在实际引用的函数名或变量名，不把注释作为推断依据。
        breaks = [m.start() for m in re.finditer("\n", code)]

        def priority(match, breaks=breaks, last_read=last_read):
            line = bisect_left(breaks, match.start(1)) + 1
            return last_read.get(match[1], 0) <= line

        for token in sorted(candidates, key=priority):
            if token[1] in _IGNORED_TOKENS:
                continue
            start, end = token.span(1)
            blank = code[:start] + "___(1)___" + code[end:]
            if (
                re.findall(r"___\((\d+)\)___", blank) == ["1"]
                and blank.replace("___(1)___", token[1]) == code
            ):
                return blank, token[1]
    return None
