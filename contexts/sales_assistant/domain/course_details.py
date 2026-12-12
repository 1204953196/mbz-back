"""识别用户点名询问的课程事实，避免把单门视频时长当成班型学习周期。"""

import re
import unicodedata

_QUESTION = re.compile(
    r"(?:请问一下|请问|我想了解一下|我想知道|想问一下)?\s*"
    r"(?P<target>.+?)\s*(?:这门课(?:程)?|这堂课|这门|的课程|的课|课程|的)?\s*"
    r"(?P<field>(?:总?时长(?:是多少|是多久|多长)?|(?:一共|总共)?(?:需要|有|要|是)?"
    r"(?:多长时间|多久|多少分钟|几个小时)|(?:主要|具体)?(?:讲|学)(?:些什么|了什么|什么)|课程简介|简介))"
    r"(?:啊|呀|呢|吗)?[？?。！!\s]*"
)


def course_detail_question(message: str, last_course: str | None = None) -> tuple[str, str, bool] | None:
    text = unicodedata.normalize("NFKC", message).strip()
    match = _QUESTION.fullmatch(text)
    if not match:
        return None
    raw = match["target"].strip()
    quoted = raw.startswith("《") and raw.endswith("》") and raw.count("《") == 1
    name = raw[1:-1].strip() if quoted else raw
    if name in {"这", "那", "它", "这个", "那个", "这门课", "那门课", "这门课程"}:
        if not last_course:
            return None
        name, quoted = last_course, True
    if not name or (not quoted and (
        len(name) < 2 or re.search(r"[，,。？！?《》]", name)
        or re.match(r"(?:一般|通常|每天|需要学|我要|你们|学员|老师|报名|上课|上班)", name)
    )):
        return None
    field = "intro" if re.search(r"讲|学|简介", match["field"]) else "duration"
    return name, field, quoted


def course_name_key(name: str) -> str:
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())
