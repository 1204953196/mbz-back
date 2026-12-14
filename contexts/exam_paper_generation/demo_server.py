"""本机验收服务，支持离线演示与真实模型。"""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.infrastructure.reviewer import QuestionReviewer
from contexts.exam_paper_generation.sample_model import SampleBatchModel
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.factory import get_llm

HERE = Path(__file__).resolve().parent
SAMPLE_FILE = HERE.parents[2] / "data" / "sourcedata.txt"
MODEL_ENV = HERE / ".env"
DEMO_CODE = "\n".join(
    [
        "def count_positive(values):",
        "    total = 0",
        "    for value in values:",
        "        if value > 0:",
        "            total += 1",
        "    return total",
        "",
        "def describe(values):",
        "    count = count_positive(values)",
        "    if count == 0:",
        '        return "none"',
        "    if count == 1:",
        '        return "one"',
        '    return "many"',
        "print(describe([0, 1, 2]))",
    ]
)
TOPIC = "遍历序列时，累加器记录满足条件的元素数量。空序列不会进入循环。"

TRACE_INPUTS = (
    (),
    (0,),
    (1,),
    (-1,),
    (0, 1),
    (-1, 2),
    (1, 2),
    (-1, -2),
    (1, 1, 1),
    (0, 0, 2),
    (2, 0, 1),
    (3, -1, 0),
    (-2, 0, -1),
    (1, 2, 3, 4),
    (0, 1, -1, 2),
    (2, 2, 0, 2),
    (-3, 3, -3, 3),
    (0, 0, 0, 0),
    (1, 0, 1, 0, 1),
    (2, -1, 4, 0, 5),
)
ESSAY_ITEMS = (
    ("为什么统计正数的累加器应从零开始？", ["尚未开始计数", "零表示未找到正数", "空输入返回零"]),
    ("说明遍历列表时，什么条件会让正数计数加一。", ["逐个访问元素", "比较元素是否大于零", "条件满足才递增"]),
    ("为什么列表包含零时，零不会计入正数个数？", ["零不大于零", "严格使用大于判断", "计数保持不变"]),
    (
        "如何区分空列表与只有负数的列表在计数时的执行过程？",
        ["空列表不进入循环", "负数列表会逐项比较", "两者最终计数均为零"],
    ),
    ("为什么 [2, 2] 应计为两个正数？", ["按元素位置遍历", "两个值都满足条件", "计数不对值去重"]),
)


def demo_responses(multi_count: int, essay_count: int) -> list[dict]:
    """按正式适配器的调用顺序提供不同题面，参考计数由样例计算。"""
    payloads: list[dict] = []
    for i, values in enumerate(TRACE_INPUTS[:multi_count]):
        count = sum(value > 0 for value in values)
        choices = [count, count + 1, count + 2, count + 3]
        correct_index = i % 4
        choices[0], choices[correct_index] = choices[correct_index], choices[0]
        payloads.append(
            {
                "stem": f"统计列表 {list(values)} 中的正数，结果是多少？",
                "options": [
                    {"label": label, "text": str(value)} for label, value in zip("ABCD", choices, strict=True)
                ],
                "indexes": [correct_index],
                "explanation": f"只有大于零的元素才计入，符合条件的元素有 {count} 个。",
            }
        )
    for stem, points in ESSAY_ITEMS[:essay_count]:
        payloads.append({"stem": stem, "points": points, "explanation": "；".join(points)})
    payloads.extend(
        [
            {
                "stem": "怎样验证正数计数函数在边界输入下工作正常？",
                "scenario": "你负责验收计数函数，只能通过公开输入与输出测试，不能修改函数实现。",
                "points": ["测试空列表", "测试包含零和负数的列表", "测试含重复正数的列表"],
                "explanation": "用不同边界输入验证计数条件，并检查重复元素是否分别计数。",
            },
            {
                "stem": "补全函数名，使 describe 能调用同一个正数计数函数。",
                "explanation": "函数定义处的名称需要和 describe 中的调用名称一致。",
            },
        ]
    )
    return payloads


class StartRequest(BaseModel):
    """选择练习或考试，以及是否附带合格的围栏代码。"""

    mode: Literal["practice", "exam"]
    provider: Literal["fake", "deepseek"] = "fake"
    with_code: bool = True


class SubmitRequest(BaseModel):
    """答案由浏览器提交，参考答案由服务端会话保存。"""

    answers: list[dict]


def reference_items(question: dict) -> list[str]:
    """从服务器保存的原题还原适合学生阅读的参考内容。"""
    reference = question["reference_answer"]
    if question["question_type"] == "multi_choice":
        options = question["options"]
        return [f"{options[index]['label']}. {options[index]['text']}" for index in reference["indexes"]]
    if question["question_type"] == "code_fill":
        return [f"第 {index} 空：{value}" for index, value in enumerate(reference["values"], 1)]
    return reference["points"]


def load_materials(path: Path) -> list[dict]:
    response = json.loads(path.read_text(encoding="utf-8-sig"))
    data = response["data"]
    if not response["success"] or data.get("hasNext") or not data.get("items"):
        raise ValueError("请提供完整的课程素材")
    return [
        dict(
            videoId=str(item["id"]),
            title=item.get("title") or "",
            courseDocument=item.get("courseDocument") or "",
            summary=item.get("summary") or "",
        )
        for item in data["items"]
    ]


def create_demo() -> FastAPI:
    """创建单会话验收应用，重启即可重置所有演示数据。"""
    app = FastAPI(title="练习闭环验收")
    questions: list[dict] = []
    active_provider = "fake"

    @app.get("/", response_class=HTMLResponse)
    def page() -> str:
        return (HERE / "demo.html").read_text(encoding="utf-8")

    @app.post("/demo/start")
    def start(request: StartRequest) -> dict:
        nonlocal active_provider
        questions.clear()
        if request.provider == "deepseek":
            # 模型配置只在后端读取。只把已清洗且有效的素材交给出题端口。
            try:
                material = load_materials(SAMPLE_FILE)
                settings = Settings(_env_file=MODEL_ENV, llm_provider="deepseek")
            except (OSError, ValueError, KeyError):
                raise HTTPException(500, "无法加载课程样例或模型配置") from None
            if not settings.deepseek_api_key:
                raise HTTPException(503, "请先在出题领域的 .env 配置 DEEPSEEK_API_KEY")
            model = get_llm(settings)
            try:
                adapter = QuestionGenerationAdapter(model, reviewer=QuestionReviewer(model))
                if request.mode == "practice":
                    material = [item for item in material if clean(item["courseDocument"])]
                    content = "\n".join(item["courseDocument"] for item in material)
                    plan = adapter.plan_counts(len(re.sub(r"\s+", "", clean(content))))
                    generated = adapter.generate(content, plan, material)
                else:
                    generated = adapter.generate_chapter_exam(material)
            finally:
                model.close()
            if not generated:
                raise HTTPException(502, "真实模型未返回有效题目，请查看服务端日志")
        else:
            generated = generate_offline(request)

        active_provider = request.provider
        for i, item in enumerate(generated, 1):
            record = dict(item.model_dump(), question_id=str(i), full_score=1)
            if rubric := getattr(item, "rubric", None):
                record["rubric"] = rubric
            questions.append(record)

        # 显式构造答题视图，提交前不把参考答案或解析交给浏览器。
        public_fields = ("question_id", "question_type", "stem", "options", "scenario", "code")
        return {
            "provider": active_provider,
            "questions": [
                {key: item[key] for key in public_fields} | {"blank_count": len(item["blanks"])}
                for item in questions
            ],
        }

    def generate_offline(request: StartRequest) -> list:
        fence = chr(96) * 3
        code = f"\n{fence}python\n{DEMO_CODE}\n{fence}" if request.with_code else ""
        material = [
            {
                "videoId": "demo-1",
                "title": "循环计数",
                "summary": TOPIC + code,
                "courseDocument": TOPIC + code,
            }
        ]
        if request.mode == "practice":
            content = material[0]["courseDocument"]
            plan = QuestionGenerationAdapter.plan_counts(len(re.sub(r"\s+", "", clean(content))))
            responses = demo_responses(plan.multi_choice, plan.short_answer)
            adapter = QuestionGenerationAdapter(SampleBatchModel(responses.__getitem__))
            generated = adapter.generate(content, plan, material)
        else:
            responses = demo_responses(20, 5)
            adapter = QuestionGenerationAdapter(SampleBatchModel(responses.__getitem__))
            generated = adapter.generate_chapter_exam(material)
        return generated

    @app.post("/demo/submit")
    def submit(request: SubmitRequest) -> dict:
        if not questions:
            raise HTTPException(409, "请先生成试卷")
        if len(request.answers) > len(questions):
            raise HTTPException(422, "作答数量超过题数")
        # 演示编排保持进程边界，两个生产者不需要互相导入。
        command = [sys.executable, "-B", "-m", "contexts.exam_grading.demo_worker"]
        if active_provider == "deepseek":
            command.extend(["--env-file", str(MODEL_ENV)])
        try:
            result = subprocess.run(
                command,
                input=json.dumps({"questions": questions, "answers": request.answers}),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=180 if active_provider == "deepseek" else 15,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "批改等待超时，请稍后重试") from None
        if result.returncode:
            raise HTTPException(500, "演示批改进程执行失败")
        # 只读取带帧标记的结果，忽略模型客户端可能写入 stdout 的运行日志。
        frames = [
            line.removeprefix("GRADE_RESULT ")
            for line in result.stdout.splitlines()
            if line.startswith("GRADE_RESULT ")
        ]
        try:
            grades = json.loads(frames[-1])
            if any(grade.get("error_code") for grade in grades):
                raise HTTPException(503, "部分题目批改失败，请重试")
            by_id = {question["question_id"]: question for question in questions}
            for grade in grades:
                question = by_id[grade["question_id"]]
                grade["reference_items"] = reference_items(question)
                grade["explanation"] = question["explanation"]
        except (IndexError, KeyError, TypeError, ValueError):
            raise HTTPException(502, "批改进程未返回有效结果") from None
        return {
            "score": round(sum(item["score"] for item in grades) * 100 / len(questions), 1),
            "grades": grades,
        }

    return app


app = create_demo()
