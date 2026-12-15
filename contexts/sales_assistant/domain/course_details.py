"""识别用户点名询问的课程事实，避免把单门视频时长当成班型学习周期。"""

import re
import unicodedata

from .catalog_questions import is_technology_name, matches_technology
from .contacts import declines_contact, has_capture_request, redact_contacts

_INTRO = re.compile(
    r"(?:你|您)?(?:请|能否|能不能|能|可以|可否|麻烦|帮我|给我|我想|想|再|详细|具体|简单){0,5}"
    r"(?:介绍|讲解|讲讲|说说|(?:了解|咨询)(?=一下|《))(?:一下|下)?\s*(?P<name>.*?)\s*(?:吗|呢)?[？?。！!]*"
)
_QUESTION = re.compile(
    r"(?:请问一下|请问|我想了解一下|我想知道|想问一下|(?:我)?想看一下)?\s*"
    r"(?P<target>.+?)\s*(?:这门课(?:程)?|这堂课|这门|的课程|的课|课程|的)?\s*"
    r"(?P<field>(?:总?时长(?:是?(?:多少(?:分钟|小时)?|多久|多长))?|(?:一共|总共)?(?:需要|有|要|是)?"
    r"(?:多长时间|多久|多少分钟|几个小时)|(?:主要|具体)?(?:讲|学)了?(?:些什么|什么(?:内容)?|哪些内容)"
    r"|(?:课程简介|简介|课程介绍|课程内容)(?:是什么|有哪些)?|(?:能不能|可以)?(?:详细)?介绍(?:一下)?))"
    r"(?:啊|呀|呢|吗)?[？?。！!\s]*"
)


def unnamed_course_intro(message: str) -> bool:
    """只要求简介，未指定课程。由会话层决定追问课名还是沿用上一门课。"""
    text = unicodedata.normalize("NFKC", message).strip()
    intro = _INTRO.fullmatch(text)
    if intro:
        text = intro["name"].strip()
        if re.fullmatch(r"(?:你们的?|[这那][门节堂])?课程?", text):
            return True
    return bool(re.fullmatch(
        r"(?:(?:我)?想看(?:一下)?)?(?:[这那][门节堂]课程?的?)?(?:课程)?(?:简介|介绍|详情)"
        r"(?:是什么)?[?。!]*", text,
    ))


def course_consultation(message: str, last_course: str | None) -> tuple[str, bool, bool] | None:
    """分离课名、适学人群和报名问题，避免把并列询问当作课名的一部分。"""
    text = unicodedata.normalize("NFKC", message).strip()
    if has_capture_request(text) or declines_contact(text) or redact_contacts(text) != text:
        return None
    match = re.fullmatch(r"[^《》]*《([^《》\n]+)》([^《》]*)", text)
    if not match:
        match = re.fullmatch(
            r"(?:请|我想)?(?:介绍|了解|咨询)(?:一下)?"
            r"([^《》,。?]{2,100}?)的((?:课程)?(?:内容|简介|介绍).+)", text,
        )
    if match:
        name, question = match[1].strip(), match[2]
    elif last_course and re.match(r"[这那]门课", text):
        name, question = last_course, text
    else:
        return None
    enrollment = bool(re.search(
        r"报名(?:方式|流程|步骤|渠道|手续|咨询)|(?:怎么|如何|在哪[里儿]?)报名", question,
    ))
    audience = bool(re.search(r"适合(?:什么|哪些|哪类|哪种|谁|人群|新手|初学|零基础)|需要什么基础", question))
    if name and (enrollment or audience or re.match(r"的?(?:课程)?内容(?:[?。!]|$)", question)):
        return name, audience, enrollment
    return None


def course_detail_question(message: str, last_course: str | None = None) -> tuple[str, str, bool] | None:
    text = unicodedata.normalize("NFKC", message).strip()
    if has_capture_request(text) or declines_contact(text):
        return None
    if last_course and re.fullmatch(r"(?:那|这门课(?:程)?|它)?适合零基础(?:的同学)?吗[？?。]*", text):
        return last_course, "requirements", True
    intro = _INTRO.fullmatch(text)
    if intro and not intro["name"].strip():
        return (last_course, "intro", True) if last_course else None
    if intro:
        name = intro["name"].strip()
        if name in {"课", "课程", "课程列表", "课程目录", "课程方向"}:
            return None
        text = name if _QUESTION.fullmatch(name) else name + "简介"
    elif re.fullmatch(r"《[^《》]+》[？?。]*", text):
        text = text.rstrip("？?。") + "简介"
    if last_course and re.fullmatch(
        r"(?:(?:主要|具体)?(?:讲|学)什么|(?:课程)?(?:简介|介绍|详情)(?:是什么)?)[？?。]*", text,
    ):
        return last_course, "intro", True
    match = _QUESTION.fullmatch(text)
    if not match:
        return None
    raw = match["target"].strip()
    quoted = raw.startswith("《") and raw.endswith("》") and raw.count("《") == 1
    name = raw[1:-1].strip() if quoted else raw
    if name == "它" or re.fullmatch(r"[这那](?:个|[个门节堂]?课程?)?", name):
        if not last_course:
            return None
        name, quoted = last_course, True
    if not name or (not quoted and (
        len(name) < 2 or re.search(r"[，,。？！?《》]", name)
        or re.match(r"(?:一般|通常|每天|需要学|我要|你们|学员|老师|报名|上课|上班)", name)
    )):
        return None
    field = "intro" if re.search(r"讲|学|简介|介绍|内容", match["field"]) else "duration"
    return name, field, quoted


def course_goal(message: str) -> str | None:
    text = unicodedata.normalize("NFKC", redact_contacts(message)).strip(" 。？?")
    if (has_capture_request(text) or declines_contact(text)
            or re.search(r"报名|就业|薪资|费用|学费|价格|发票|退款|证书|保障|多久|课时|零基础|转行", text)):
        return None
    match = re.fullmatch(
        r"(?:我)?(?:想|希望|打算)(?:学习?|做|了解|掌握|开发|实现)(.{2,50}?)[,， ]*"
        r"(?:有(?:什么|啥|没有)推荐(?:的)?(?:吗|呢)?"
        r"|(?:有(?:没有|什么|哪些)|推荐|[选学](?=哪|什么|一门|几门)|适合|该选|应该选|哪|能推荐|请推荐)"
        r".{0,10}课(?:程)?(?:推荐|吗|呢)?)"
        r"|(?:请|帮我|给我|想)?(?:推荐|找)(?:一下|一门|几门)?(.{2,45}?)(?:相关)?的?课程?", text,
    )
    if not match:
        return None
    topic = (match[1] or match[2]).strip()
    topic = re.sub(r"^(?:关于|有关|讲解|讲授|讲|介绍|涵盖|包含)", "", topic).strip()
    if topic in {"合适", "适合我", "相关", "其他", "其它", "什么", "一下", "一门", "几门", "哪门"}:
        return None
    return topic if len(topic) >= 2 else None


def course_name_key(name: str) -> str:
    return "".join(unicodedata.normalize("NFKC", name).casefold().split())


def bare_course_name(message: str) -> str | None:
    """单独粘贴的文字只作为查名候选，必须命中在售课程才能改变会话。"""
    text = unicodedata.normalize("NFKC", message).strip().rstrip("。!?").strip()
    if not re.fullmatch(r"[\w +#&.():/-]{2,255}", text) or not re.search(r"[^\W\d_]", text):
        return None
    if re.search(r"(?:吗|呢|什么|怎么办|多久|多少钱|多少元|如何报名)$", text):
        return None
    if has_capture_request(text) or declines_contact(text) or redact_contacts(text) != text:
        return None
    return re.sub(r"^(?:我)?想了解\s*", "", text) or None


def course_title_term(target: str) -> str:
    """用户常在课名后另加“课程”。保留原名供精确匹配，缩短的词仅用于找候选。"""
    return re.sub(r"(?:这门|相关|的)?课程?$", "", target) or target


def course_title_matches(target: str, title: str, *, bare: bool) -> bool:
    """完整名称优先。单独输入简称时匹配标题首尾，避免将日常词误作课名。"""
    key = course_name_key(title)
    if target == key:
        return True
    if bare:
        target = course_title_term(target)
        if target == key:
            return True
    if is_technology_name(target):
        if matches_technology(title, target):
            return True
        if target in {"java", "go", "golang", "ai"}:
            return False
    if len(target) < 4 and target not in {"c++", "git", "vue"}:
        return False
    if not bare:
        return target in key
    stem = re.sub(r"^第[一二三四五六七八九十百零\d]+模块:?", "", key)
    return stem.startswith(target) or (len(target) >= 4 and stem.endswith((target, f"({target})")))


def _topic_overlap(topic: str, text: str) -> float:
    if topic.isascii():
        return float(bool(re.search(rf"(?<![a-z]){re.escape(topic)}(?![a-z])", text)))
    pairs = {topic[pos:pos + 2] for pos in range(len(topic) - 1)}
    return sum(pair in text for pair in pairs) / len(pairs)


def course_relevance(goal: str, facts: str, similarity: float) -> float:
    topic = course_name_key(goal)
    text = course_name_key(facts)
    if len(topic) < 2:
        return 0.0
    parts = re.split(r"以及|[、,和与]", topic)
    if len(parts) > 1 and all(len(part) >= 2 for part in parts):
        coverage = [_topic_overlap(part, text) for part in parts]
        average = sum(coverage) / len(coverage)
        if min(coverage) > 0 and (
            all(score == 1 for score in coverage)
            or (average >= 0.6 and any(len(part) >= 4 and part in text for part in parts))
            or (min(coverage) >= 0.25 and average >= 0.45 and similarity >= 0.45)
        ):
            return 0.55 * average + 0.45 * similarity
    overlap = _topic_overlap(topic, text)
    if overlap < 0.6 and similarity < 0.64:
        return 0.0
    listed = (
        len(topic) >= 6 and overlap >= 0.8
        and re.search(rf"{re.escape(topic[:-2])}[、,和与][^。！？]{{0,32}}{re.escape(topic[-2:])}", text)
    )
    if overlap < 1 and similarity < 0.4 and not listed:
        return 0.0
    return 0.55 * overlap + 0.45 * similarity
