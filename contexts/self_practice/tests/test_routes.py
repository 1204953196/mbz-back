"""在独立 FastAPI 应用中验证练习路由的冻结 HTTP 契约。"""

from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.handlers import register_exception_handlers
from api.routes.practice import get_practice_service, router


def test_practice_routes_use_frozen_paths_and_fields():
    service = Mock()
    service.available.return_value = {"videos": [{"video_id": "2038618714734256130", "title": "循环"}]}
    service.start.return_value = {"practice_id": "pr_test", "session_type": "practice"}
    service.exam.return_value = {"practice_id": "pr_exam", "session_type": "chapter_exam"}
    service.submit.return_value = {"practice_id": "pr_test", "total_score": 50}
    service.history.return_value = {"items": [], "total": 0, "page": 2, "page_size": 5}
    service.detail.return_value = {
        "practice_id": "pr_test",
        "student_id": "stu",
        "session_type": "practice",
        "status": "submitted",
    }
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/practice")
    app.dependency_overrides[get_practice_service] = lambda: service
    base = "/api/v1/practice"
    with TestClient(app) as client:
        videos = client.get(f"{base}/available-videos", params={"studentId": "stu", "courseId": "course"})
        assert videos.json()["data"]["videos"][0]["videoId"] == "2038618714734256130"
        start = client.post(
            f"{base}/start",
            json={
                "studentId": "stu",
                "courseId": "course",
                "courseDocument": "教材",
                "videos": [{"videoId": "2038618714734256130"}],
            },
        )
        assert start.json()["data"]["practiceId"] == "pr_test"
        service.start.assert_called_once_with("stu", "course", ["2038618714734256130"], "教材")
        exam = client.post(
            f"{base}/chapter-exam",
            json={
                "studentId": "stu",
                "courseId": "course",
                "chapterId": "chapter",
                "videos": [],
            },
        )
        assert exam.json()["data"]["sessionType"] == "chapter_exam"
        missing_header = client.post(f"{base}/submit", json={"practiceId": "pr_test"})
        assert missing_header.status_code == 400
        service.submit.assert_not_called()
        submitted = client.post(
            f"{base}/submit",
            headers={"X-Student-Id": "stu"},
            json={
                "practiceId": "pr_test",
                "answers": [{"questionId": "q_test", "answer": [0]}],
            },
        )
        assert submitted.json()["data"]["totalScore"] == 50
        service.submit.assert_called_once_with("stu", "pr_test", [{"question_id": "q_test", "answer": [0]}])
        history = client.get(f"{base}/history", params={"studentId": "stu", "page": 2, "pageSize": 5})
        assert history.json()["data"]["pageSize"] == 5
        detail = client.get(f"{base}/pr_test", headers={"X-Student-Id": "stu"})
        assert detail.json()["data"]["studentId"] == "stu"
