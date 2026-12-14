"""手动联调。合成样本和明确选择的本地教材分开执行，调用会产生费用。"""

import argparse
import json
import re
from pathlib import Path
from time import monotonic

from contexts.exam_grading.evaluate import evaluate, samples
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.infrastructure.reviewer import QuestionReviewer
from contexts.self_practice.infrastructure.model_usage import PracticeUsage
from contexts.self_practice.teacher_review import export_review
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.factory import get_llm

LESSONS = [
    (
        "列表与拷贝",
        """列表保持插入顺序，允许重复和异构元素。下标从零开始，负一下标取末尾元素。
切片左闭右开，越界会截断，下标访问越界则引发 IndexError。步长不能为零，负步长可逆序。
append 将参数整体追加，extend 逐个追加可迭代对象中的元素。两者原地修改并返回 None。
赋值只绑定同一对象。全切片生成新列表，外层增删互不影响，但内部可变对象仍共享。
修改共享的内层列表，两个外层都可见。要隔离嵌套列表可逐层复制或使用 deepcopy。
列表乘法重复引用而不复制内部列表，二维列表应通过推导式逐行新建。""",
    ),
    (
        "字典与集合",
        """字典建立键值映射，键必须可哈希。字符串可作键，列表不可作键。
重复写入同一个键会覆盖旧值。迭代字典默认得到键，items 提供键值对。直接索引缺失键会引发
KeyError。get 可指定缺失默认值且不插入新项，setdefault 在缺失时插入默认值并返回它。
字典从 Python 3.7 起保证插入顺序，更新已有键不改变其位置。集合不保证遍历顺序，可用于去重。
交集保留双方共有元素，差集保留仅在左侧的元素，并集合并双方元素且去重。
空花括号创建字典，空集合需用 set()。""",
    ),
    (
        "排序与迭代",
        """sorted 接受可迭代对象，返回新的列表，不重排原列表。
list.sort 原地排序，返回 None。两者都支持 key 提取比较键及 reverse=True 降序，排序稳定，
相同键保留输入相对次序。多轮稳定排序应先按次关键字排序，再按主关键字排序。
enumerate 默认从零编号，也可用 start 指定起点。zip 默认在最短输入耗尽时停止。
生成器惰性地产生值，适合逐条处理大型输入，耗尽后不能自动重新开始。
需要重复遍历的少量数据可先物化为列表。循环中删除正在遍历的列表元素可能跳过后继元素，
可遍历副本或用推导式生成新列表。""",
    ),
    (
        "订单汇总",
        """每行订单是字典，包含订单号 id 和以分为单位的整数 amount。
按输入顺序处理，空订单号和非正金额跳过。仅对有效订单去重，同一订单号取首笔有效金额。
用集合记录已计入的订单号，用列表记录有效金额。总金额为有效金额之和，无有效订单时总金额为零。
返回有效订单数、总金额和最高单笔金额。空列表求最大值要提供默认值。批量对账时应避免重复计费，
也不能因为前一条无效记录而丢弃后来的有效记录。
~~~python
def summarize(rows):
    seen = set()
    amounts = []
    for row in rows:
        order_id = row.get("id")
        amount = row.get("amount", 0)
        if not order_id or amount <= 0:
            continue
        if order_id in seen:
            continue
        seen.add(order_id)
        amounts.append(amount)
    total = sum(amounts)
    peak = max(amounts, default=0)
    return len(amounts), total, peak
~~~""",
    ),
]


def course_materials(mode: str, path: Path) -> list[dict]:
    """仅允许同章八份教材，使用本地序号，舍弃全部课程元数据。"""
    rows = json.loads(path.read_text("utf-8-sig"))["data"]["items"]
    if len(rows) != 8 or len({r["chapterId"] for r in rows}) != 1 or not rows[0]["chapterId"]:
        raise ValueError("课程样本范围不一致")
    fields = ("title", "summary", "courseDocument") if mode == "course-exam" else ("courseDocument",)
    result = []
    for i, row in enumerate(rows):
        item = {"videoId": str(i)}
        for field in fields:
            body = clean(row[field])
            body = "\n".join(
                line
                for line in body.splitlines()
                if not re.search(
                    r"老师|微信|扫码|联系|账号|手机|邮箱|进度|学号|加群|公众号|://|www\.|\b\S+@\S+|\d{9,}|(?:\w+\.)+(?:org|cn|com)\b",
                    line,
                    re.I,
                )
            )
            if not body.strip() or any(str(record["id"]) in body for record in rows):
                raise ValueError("素材缺失或含来源标识")
            item[field] = body
        result.append(item)
    return result


def run_paper(usage, mode, retries, review_out=None):
    source = "summary" if mode == "exam" else "courseDocument"
    videos = [{"videoId": str(i), "title": title, source: text} for i, (title, text) in enumerate(LESSONS)]
    if mode.startswith("course-"):
        videos = course_materials(mode, Path("../data/sourcedata.txt"))
    writer = QuestionGenerationAdapter(
        usage.generate, reviewer=QuestionReviewer(usage.review), retries=retries
    )
    start = monotonic()
    if mode in ("exam", "course-exam"):
        paper = writer.generate_chapter_exam(videos)
    else:
        content = "\n".join(v["courseDocument"] for v in videos)
        paper = writer.generate(content, writer.plan_counts(len("".join(content.split()))), videos)
    print(
        json.dumps(
            dict(
                mode=mode,
                questions=len(paper),
                generation_s=round(monotonic() - start, 2),
                degraded=sum(q.review_degraded for q in paper),
            )
        ),
        flush=True,
    )
    if review_out is not None:
        export_review(paper, review_out)
    if mode.startswith("course-"):
        return
    questions, answers = [], []
    for i, q in enumerate(paper):
        question = dict(q.model_dump(), question_id=str(i), full_score=1)
        if q.rubric:
            question["rubric"] = q.rubric
        questions.append(question)
        ref = q.reference_answer
        answer = "。".join(ref["points"]) if "points" in ref else ref.get("indexes", ref.get("values"))
        answers.append(dict(question_id=str(i), answer=answer))
    start = monotonic()
    grades = GradingAdapter(usage.grade).grade(questions, answers)
    print(
        json.dumps(
            dict(
                grading_s=round(monotonic() - start, 2),
                full=sum(g.score == 1 for g in grades),
                invalid=sum(bool(g.error_code) for g in grades),
                subjective=[g.score for g, q in zip(grades, paper, strict=True) if q.rubric],
            )
        )
    )
    if any(g.error_code for g in grades):
        raise SystemExit(1)


def compare_grading(usage):
    # 两个并发档位使用完全相同的六份输入，样本预期分数不进入模型请求。
    cases = [row for row in samples() if not row["id"].endswith("-2")]
    questions = [dict(row["question"], question_id=row["id"]) for row in cases]
    answers = [dict(question_id=row["id"], answer=row["answer"]) for row in cases]
    for limit in (1, 3):
        before = usage.snapshot()
        start = monotonic()
        results = GradingAdapter(usage.grade, concurrency=limit).grade(questions, answers)
        elapsed = monotonic() - start
        after = usage.snapshot()
        scores = [None if x.error_code else x.score for x in results]
        print(
            json.dumps(
                dict(
                    concurrency=limit,
                    seconds=round(elapsed, 2),
                    scores=scores,
                    calls=after["calls"] - before["calls"],
                    tokens=after["total_tokens"] - before["total_tokens"],
                )
            )
        )
        if [g.question_id for g in results] != [row["id"] for row in cases] or None in scores:
            raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        required=True,
        choices=["probe", "stability", "practice", "exam", "compare", "course-practice", "course-exam"],
    )
    parser.add_argument("--retries", type=int, choices=range(2), default=1)
    parser.add_argument("--review-out", type=Path, help="导出教师复核包到新目录")
    args = parser.parse_args()
    if args.review_out and (
        args.live not in ("practice", "exam", "course-practice", "course-exam")
        or args.review_out.exists()
        or not args.review_out.parent.is_dir()
    ):
        parser.error("仅整卷模式支持复核导出，请使用已有父目录下的新目录")
    mode = args.live
    settings = Settings(_env_file="contexts/exam_paper_generation/.env")
    if not (
        settings.llm_provider == "deepseek"
        and settings.deepseek_api_key
        and settings.deepseek_base_url.rstrip("/") == "https://api.deepseek.com"
    ):
        parser.error("请配置官方 DeepSeek 接口")
    model = get_llm(settings)
    usage = PracticeUsage(model)
    started = monotonic()
    try:
        if mode == "probe":
            row = samples()[0]
            grade = GradingAdapter(usage.grade).grade(
                [row["question"]], [dict(question_id=row["question"]["question_id"], answer=row["answer"])]
            )[0]
            print(json.dumps(dict(score=grade.score, expected=row["expected"], error=grade.error_code)))
            if grade.error_code:
                raise SystemExit(1)
        elif mode == "compare":
            compare_grading(usage)
        elif mode == "stability":
            print(json.dumps(evaluate(usage.grade, samples())))
        else:
            run_paper(usage, mode, args.retries, args.review_out)
    finally:
        print(
            json.dumps(
                dict(model=settings.llm_model, elapsed_s=round(monotonic() - started, 2), **usage.snapshot())
            )
        )
        model.close()


if __name__ == "__main__":
    main()
