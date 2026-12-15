"""将课程目录查询与方向选择分开。这里只提取检索条件，不保存任何课程数据。"""

import re
import unicodedata
from dataclasses import dataclass

from .contacts import declines_contact, has_capture_request, redact_contacts

# 只接受有明确查课语境的技术名称，避免把账号、普通英文或缩写当作课程。
_TECH = re.compile(
    r"(?<![a-z0-9_])(?:javascript|typescript|java(?:se|ee)?|python|golang|go|rust|c\+\+|c#|"
    r"kotlin|swift|php|ruby|scala|vue|react|spring(?:boot)?|docker|mysql|sql|linux|"
    r"langchain|agent|transformer|pytorch|jquery|redis|node\.js)(?![a-z0-9_])", re.I,
)
_AVAILABILITY = re.compile(
    r"查[询到一找看下]|搜[索到一下]|在售|开没开|开设|开了|有没有|哪[些几]|有.{0,25}(?:课|班)|"
    r"(?:课程?|班).{0,7}(?:有吗|开吗|开班吗|在开)|想找|目录|课名"
)
_MISSING = re.compile(r"没(?:有)?(?:看到|看见|找到|搜到|查到|显示)|找不到|搜不到|查不到|打不开|无法加载")
_SWITCH = re.compile(r"(?:改学|转(?:向|到|学|做|为)?|换成|换到)\s*$")
_OTHER = re.compile(r"(?:另(?:外)?|剩下|其余)(?:的)?(?:那|这|一)?门|换一门")
_PREREQUISITES = re.compile(r"先修|前置知识|入学前|基础要求|需要.{0,8}基础|要.{0,8}掌握|门槛|适合零基础")
_REQUIREMENT = re.compile(
    r"[^。！？\n]*(?:先修|前置要求|须掌握|需要掌握|需具备|要求具备|基础要求)[^。！？\n]*"
)


@dataclass(frozen=True)
class CatalogQuery:
    kind: str
    terms: tuple[str, ...] = ()


def direction_term(message: str) -> str | None:
    """剥离选课问法，剩下的词还须与目录节点完整匹配。保留具体课名和复合咨询。"""
    text = "".join(unicodedata.normalize("NFKC", message).casefold().split()).strip("。!?")
    if (not text or len(text) > 90 or "《" in text or has_capture_request(text)
            or declines_contact(text) or redact_contacts(text) != text):
        return None
    if re.search(
        r"费用|学费|价[钱格]|多少钱|报名|发票|课时|时长|多久|就业|薪资|联系|适合|区别|还是|自学", text,
    ):
        return None
    text = re.sub(
        r",?(?:请|能否|可以)?(?:给我|帮我)?推荐(?:一下|几门|一门)?课程?[吗呢]?$", "", text,
    ) or text
    term = re.sub(
        r"^(?:你好,?)?(?:请问|请|麻烦)?(?:能不能|能否|可以|能)?(?:帮我|给我)?(?:那就|我)?"
        r"(?:想要|想|打算)?(?:选择|选了?|改选|改学|换成|换到|学习?|看|了解|咨询|介绍|推荐)?"
        r"(?:一下|下|一门|几门|一些)?(?:关于)?", "", text,
    )
    term = re.sub(
        r"(?:这个)?(?:方向|分类)?(?:下面|下|相关)?的?,?(?:都)?"
        r"(?:(?:有(?:哪些|什么|啥|几门|没有)|怎么选|如何选)?(?:二级|学习)?(?:方向|分类|课程?|子类)"
        r"(?:有哪些|有什么|可以推荐|推荐|怎么选)?|有(?:什么|啥|没有)推荐|怎么选|推荐一下)?[吗呢吧呀]?$",
        "", term,
    )
    if not term:
        return "" if "推荐" in text else None
    if not re.fullmatch(r"[\w+#.→-]+", term) or re.search(r"怎么|如何|什么|是否|多少|哪个|哪些", term):
        return None
    if term == "ai" and message.strip().casefold() != term:
        return "人工智能"
    if term in {"前端", "后端", "数据库"}:
        return term + "开发"
    if term in {"算法岗", "应用岗", "大模型算法岗", "大模型应用岗"}:
        return "大模型" + term.removeprefix("大模型")[:-1] + "开发岗"
    return term


def is_technology_name(name: str) -> bool:
    return name.casefold() in {"ai", "大模型"} or bool(_TECH.fullmatch(name))


def catalog_query(message: str) -> CatalogQuery | None:
    if has_capture_request(message) or declines_contact(message):
        return None
    text = unicodedata.normalize("NFKC", redact_contacts(message))
    if _OTHER.search(text) and not re.search(r"不要|不想|不需要|不用|先别", text):
        return CatalogQuery("other", tuple(re.findall(r"《([^《》\n]{1,100})》", text)))
    if (re.search(r"订单|库存|购物车", text) and re.search(r"项目|模块|毕设|系统|平台|网站|电商", text)
            and re.search(r"课程|哪门|哪些模块|教不教", text)):
        return CatalogQuery("project", tuple(dict.fromkeys(re.findall(r"订单|库存|购物车", text))))
    tokens = list(_TECH.finditer(text))
    if len(tokens) >= 2 and _SWITCH.search(text[:tokens[-1].start()]) and re.search(
        r"课程|哪门|哪些课|比较|经验|怎么选", text,
    ):
        return CatalogQuery("experience", (tokens[0][0], tokens[-1][0]))
    if not tokens and _MISSING.search(text) and re.search(r"课程|课名|卡片|服务|列表|那节课|那门课", text):
        return CatalogQuery("missing")
    if not tokens or not _AVAILABILITY.search(text) or "《" in text:
        return None
    if re.search(r"方向|岗位|课|班|教|开设", text) and not re.search(
        r"选了|哪些方向|什么方向|可选方向|学费|发票|报名费|证书|优惠|报名流程|先修|工时|薪资|就业|备注|"
        r"时长|多久|课程内容|课程大纲|能学吗|可以学吗|课时|多少钱|转行|入门难|能跟上", text,
    ):
        return CatalogQuery("availability", tuple(dict.fromkeys(m[0] for m in tokens)))
    return None


def prerequisite_target(message: str, last_course: str | None) -> str | None:
    if not _PREREQUISITES.search(message):
        return None
    title = re.search(r"《([^《》\n]{1,100})》", message)
    if title:
        return title[1]
    if re.search(r"这门|那门|这堂|刚才的课|这节课", message):
        return last_course
    return None


def prerequisite_answer(intro: str) -> str:
    requirement = _REQUIREMENT.search(intro)
    if requirement:
        return requirement[0].strip() + "。"
    if re.search(r"(?:^|[。；，\n])\s*(?:本课程?|本模块)?(?:适合零基础|无需编程基础|无须编程基础)", intro):
        return "适合零基础学习。"
    return (
        "的课程简介未列明先修要求，无法据此判断是否适合直接入学。"
        "请向工作人员说明您的编程经验，确认需要掌握的语言基础、开发环境及是否有入学自测。"
    )


def matches_technology(name: str, term: str) -> bool:
    # 不将 JavaScript 归作 Java，也不能用 Go 命中 Django。
    token = {"go": "(?:go|golang)", "golang": "(?:go|golang)", "java": "java(?:se|ee)?"}.get(
        term.casefold(), re.escape(term),
    )
    return bool(re.search(rf"(?<![a-z]){token}(?![a-z])", name, flags=re.I))
