"""验证演示页面调用的两个接口及答题数据边界。"""

import json
from subprocess import CompletedProcess

from fastapi.testclient import TestClient

from contexts.exam_paper_generation import demo_server
from contexts.exam_paper_generation.demo_server import create_demo
from contexts.exam_paper_generation.sample_model import SampleBatchModel


def test_demo_can_start_and_grade_an_exam():
    """先确认答题响应隐藏参考答案，再验证三种代表性作答。"""
    with TestClient(create_demo()) as client:
        assert client.get("/").status_code == 200
        assert client.post("/demo/submit", json={"answers": []}).status_code == 409
        response = client.post("/demo/start", json={"mode": "exam", "with_code": True})
        assert response.status_code == 200
        questions = response.json()["questions"]
        assert len(questions) == 27
        assert len({question["stem"] for question in questions}) == 27
        assert all(
            not {"reference_answer", "explanation", "blanks"}.intersection(question) for question in questions
        )
        selected = [
            next(q for q in questions if q["question_type"] == kind)
            for kind in ("multi_choice", "code_fill", "short_answer")
        ]
        answers = [
            dict(question_id=q["question_id"], answer=answer)
            for q, answer in zip(
                selected,
                [[0], ["count_positive"], "从零开始"],
                strict=True,
            )
        ]
        response = client.post("/demo/submit", json={"answers": answers})
        assert response.status_code == 200
        result = response.json()
        grades = {grade["question_id"]: grade for grade in result["grades"]}
        assert [grades[q["question_id"]]["score"] for q in selected] == [1, 1, 0.5]
        assert [grades[q["question_id"]]["reference_items"][0] for q in selected] == [
            "A. 0",
            "第 1 空：count_positive",
            "尚未开始计数",
        ]
        assert all(grades[q["question_id"]]["explanation"] for q in selected)
        assert result["score"] == 9.3
        assert len(grades) == 27


def test_demo_exam_without_code_returns_26_questions():
    with TestClient(create_demo()) as client:
        response = client.post("/demo/start", json={"mode": "exam", "with_code": False})
        assert response.status_code == 200
        questions = response.json()["questions"]
        assert len(questions) == 26
        assert all(question["question_type"] != "code_fill" for question in questions)


def test_demo_practice_has_distinct_prompts():
    with TestClient(create_demo()) as client:
        response = client.post("/demo/start", json={"mode": "practice", "with_code": True})
        assert response.status_code == 200
        questions = response.json()["questions"]
        assert len(questions) == 15
        assert len({question["stem"] for question in questions}) == 15


def test_live_mode_loads_course_text_and_starts_each_generation_again(monkeypatch):
    """用端口替身验证真实模式的请求路径，避免测试读取本地密钥。"""
    models = []

    class RecordingModel(SampleBatchModel):
        def close(self):
            self.closed = True

    def model_factory(settings):
        assert settings.llm_provider == "deepseek"
        round_number = len(models) + 1
        model = RecordingModel(
            lambda slot: {
                "stem": f"模型回合 {round_number} 题位 {slot}",
                "explanation": "模型解析",
                "options": [{"label": label, "text": label} for label in "ABCD"],
                "indexes": [0],
                "points": ["甲", "乙", "丙"],
                "scenario": "测试场景",
            }
        )
        models.append(model)
        return model

    def run_grader(command, **kwargs):
        assert command[-2:] == ["--env-file", str(demo_server.MODEL_ENV)]
        payload = json.loads(kwargs["input"])
        assert payload["answers"][0]["answer"] == [0]
        return CompletedProcess(
            command, 0, stdout='模型日志\nGRADE_RESULT [{"question_id":"1","score":1}]', stderr=""
        )

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(demo_server, "get_llm", model_factory)
    monkeypatch.setattr(demo_server.subprocess, "run", run_grader)
    monkeypatch.setattr(
        demo_server,
        "load_materials",
        lambda _: [
            {
                "videoId": "sample",
                "title": "课程标题",
                "courseDocument": "[课件原文](https://example.com)",
                "summary": "[考试摘要](https://example.com)",
            }
        ],
    )

    with TestClient(create_demo()) as client:
        first = client.post("/demo/start", json={"mode": "practice", "provider": "deepseek"}).json()
        second = client.post("/demo/start", json={"mode": "exam", "provider": "deepseek"}).json()
        assert first["provider"] == second["provider"] == "deepseek"
        assert first["questions"][0]["stem"] != second["questions"][0]["stem"]
        for model, material in zip(models, ("课件原文", "课程标题\n考试摘要"), strict=True):
            assert {json.loads(call["messages"][1]["content"])["material"] for call in model.calls} == {
                material
            }
        assert all(model.closed for model in models)
        response = client.post("/demo/submit", json={"answers": [{"question_id": "1", "answer": [0]}]})
        assert response.status_code == 200
