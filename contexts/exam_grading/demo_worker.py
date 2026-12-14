"""本机验收页的批改入口，通过标准输入输出交换 JSON。"""

import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.fake import FakeLLMAdapter


class DemoGrader(FakeLLMAdapter):
    """离线演示始终给出半分，并按样例题的实际权重拆分。"""

    def chat(self, messages, **kwargs):
        result = super().chat(messages, **kwargs)
        payload = json.loads(messages[1]["content"])
        if "items" in payload:
            grades = [
                dict(
                    slot=r["slot"],
                    decision="partial_both",
                    first_reason="示例",
                    second_reason="示例",
                    feedback="离线演示反馈，请对照参考要点自评。",
                )
                for r in payload["items"]
            ]
            return result.model_copy(update={"content": json.dumps({"grades": grades})})
        question = payload["question"]
        if rubric := question.get("rubric"):
            data = json.loads(result.content)
            data["dimension_scores"] = [
                dict(name=d["name"], max_score=d["max_score"], score=d["max_score"] / 2, reason="演示半分")
                for d in rubric
            ]
            return result.model_copy(update={"content": json.dumps(data)})
        return result


def main() -> None:
    """按启动参数调用真实模型或使用离线回应，统一走正式判分。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path)
    options = parser.parse_args()
    payload = json.load(sys.stdin)
    model = DemoGrader(
        default_response=json.dumps(
            {
                "is_correct": False,
                "score": 0.5,
                "feedback": "离线演示反馈，请对照参考要点自评。",
            },
            ensure_ascii=False,
        )
    )
    # stdout 只传业务 JSON。批改日志走 stderr，以免异常日志破坏结果解析。
    with redirect_stdout(sys.stderr):
        if options.env_file:
            settings = Settings(_env_file=options.env_file, llm_provider="deepseek")
            model = get_llm(settings)
        try:
            grades = GradingAdapter(model).grade(payload["questions"], payload["answers"])
        finally:
            if options.env_file:
                model.close()
    # 给结果加帧标记。即使第三方日志绑定了原 stdout，调用方仍能定位 JSON 结果。
    sys.stdout.write(
        "\nGRADE_RESULT " + json.dumps([grade.model_dump() for grade in grades], ensure_ascii=True)
    )


if __name__ == "__main__":
    main()
