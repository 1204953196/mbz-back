"""从学生原稿和逐题核过的对客答复构建销售知识库。"""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[3] / "data"
STUDENT_SOURCE = DATA / "sales_faq" / "student.md"
REPLIES = DATA / "sales_faq" / "replies.json"
PUBLISHED_FAQ = DATA / "faq.md"


def render_sales_faq(source_path: Path, replies_path: Path = REPLIES) -> str:
    # 后半部是没有标准答案的演练题，不属于直接发布的问答。
    source = source_path.read_text(encoding="utf-8-sig").partition("\n## 学生咨询场景题库")[0].strip()
    review = json.loads(replies_path.read_text(encoding="utf-8"))
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    if digest != review["source_sha256"]:
        raise ValueError(f"学生 FAQ 原稿已变化，请复核受影响的答案和验收事实。原稿 SHA-256 为 {digest}")

    entries = re.findall(r"^### ([^\n]+)\n(.*?)(?=^### |\Z)", source, re.MULTILINE | re.DOTALL)
    titles = {title for title, _ in entries}
    student_replies = review["student_replies"]
    platform_replies = review["platform_replies"]
    if not titles or len(titles) != len(entries) or titles != set(student_replies):
        raise ValueError("每道学生原题须有唯一的对客答复设置")
    if titles & platform_replies.keys():
        raise ValueError("平台补充题与学生原题重名")

    answers = {}
    for title, original in entries:
        reply = student_replies[title]
        # null 表示该题使用原稿全文。空字符串是编辑错误。
        answers[title] = original.strip() if reply is None else reply
    answers.update(platform_replies)
    for alternate, target in review["alternate_titles"].items():
        if alternate in answers or target not in titles:
            raise ValueError(f"FAQ 备用标题配置有误：{alternate}")
        answers[alternate] = answers[target]
    blocks = ["# 售前 FAQ 语料\n\n本文件由 `python -m scripts.build_sales_faq` 生成。"]
    for title, reply in answers.items():
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError(f"FAQ 答复为空：{title}")
        blocks.append(f"## Q: {title}\nA: {reply.strip()}")
    return "\n\n".join(blocks) + "\n"


@lru_cache(maxsize=1)
def sales_faq_text() -> str:
    return render_sales_faq(STUDENT_SOURCE)


@lru_cache(maxsize=1)
def routing_catalog() -> dict[str, str]:
    entries = dict(re.findall(r"^## Q: (.+?)\nA: ([\s\S]*?)(?=\n## Q: |\Z)", sales_faq_text(), re.MULTILINE))
    notes = json.loads(REPLIES.read_text(encoding="utf-8"))["routing_notes"]
    if notes.keys() - entries.keys():
        raise ValueError("路由说明引用了未知 FAQ")
    return {title: notes.get(title, body.strip()) for title, body in entries.items()}


@lru_cache(maxsize=1)
def canonical_topics() -> dict[str, str]:
    aliases = json.loads(REPLIES.read_text(encoding="utf-8"))["alternate_titles"]
    return {title: scope for title, scope in routing_catalog().items() if title not in aliases}
