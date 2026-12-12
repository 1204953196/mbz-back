"""用上游接口样例离线验证素材交接和出题来源。"""

import argparse
import json
import re
from pathlib import Path

from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.sample_model import SampleBatchModel


def load_materials(path: Path) -> list[dict[str, str]]:
    """将本地完整接口快照转换为出题端口使用的逐条素材。"""
    response = json.loads(path.read_text(encoding="utf-8-sig"))
    data = response["data"]
    if not response["success"] or data.get("hasNext"):
        raise ValueError("请提供成功且包含完整课程的接口样例")

    # 模拟调用方映射。数字 ID 在 Python 精确解析后直接转字符串。
    materials = [
        {
            "videoId": str(item["id"]),
            "courseDocument": item.get("courseDocument") or "",
            "title": item.get("title") or "",
            "summary": item.get("summary") or "",
        }
        for item in data["items"]
    ]
    if not materials:
        raise ValueError("接口样例不包含课程素材")
    return materials


def check_sample(path: Path) -> tuple[int, int, int]:
    """使用接口样例离线验证练习、考试题量与来源。"""
    materials = load_materials(path)
    practice_materials = [item for item in materials if clean(item["courseDocument"])]
    exam_materials = [item for item in materials if clean(item["summary"])]
    if not practice_materials or not exam_materials:
        raise ValueError("样例必须同时包含可用课件文本和课程摘要")

    # 同一份固定输出包含四种题型的必需字段，便于检查实际编排而不引入模型波动。
    fake = SampleBatchModel(
        lambda slot: {
            "stem": f"样例题干 {slot}",
            "explanation": "样例解析",
            "options": [{"label": label, "text": label} for label in "ABCD"],
            "indexes": [0],
            "points": ["第一点", "第二点", "第三点"],
            "scenario": "样例场景",
        }
    )
    adapter = QuestionGenerationAdapter(fake)
    merged = "\n".join(item["courseDocument"] for item in practice_materials)
    plan = adapter.plan_counts(len(re.sub(r"\s+", "", clean(merged))))
    practice = adapter.generate(merged, plan, practice_materials)
    exam = adapter.generate_chapter_exam(materials)
    for questions, allowed, minimum in (
        (practice, practice_materials, plan.multi_choice + plan.short_answer + plan.scenario),
        (exam, exam_materials, 26),
    ):
        ids = {record["videoId"] for record in allowed}
        if len(questions) not in (minimum, minimum + 1):
            raise ValueError("样例生成题量与计划不符")
        if any(question.video_id not in ids for question in questions):
            raise ValueError("输出题目未关联到有效素材")
    return len(materials), len(practice), len(exam)


def main() -> None:
    """命令行只输出统计，教材、模型配置和密钥均无需提供给真实服务。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path, help="上游视频列表接口响应的本地 JSON 文件")
    args = parser.parse_args()
    material, practice, exam = check_sample(args.sample)
    print(f"素材 {material} 条，练习 {practice} 题，考试 {exam} 题")


if __name__ == "__main__":
    main()
