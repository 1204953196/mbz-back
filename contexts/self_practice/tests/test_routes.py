"""在独立 FastAPI 应用中验证练习路由的冻结 HTTP 契约。"""

from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.handlers import register_exception_handlers
from api.routes.practice import (
    PracticeIdentity,
    get_practice_identity,
    get_practice_service,
    get_practice_tasks,
    router,
)
from shared.common.exception.base import NotFoundException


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
    app.dependency_overrides[get_practice_identity] = lambda: PracticeIdentity("stu")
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
        service.start.assert_called_once_with(
            "stu", "course", ["2038618714734256130"], "教材", course_title=None
        )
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
        mismatched_header = client.post(
            f"{base}/submit", headers={"X-Student-Id": "other"}, json={"practiceId": "pr_test"}
        )
        assert mismatched_header.status_code == 403
        service.submit.assert_not_called()
        submitted = client.post(
            f"{base}/submit",
            json={
                "practiceId": "pr_test",
                "answers": [{"questionId": "q_test", "answer": [0]}],
            },
        )
        assert submitted.json()["data"]["totalScore"] == 50
        service.submit.assert_called_once_with("stu", "pr_test", [{"question_id": "q_test", "answer": [0]}])
        history = client.get(f"{base}/history", params={"studentId": "stu", "page": 2, "pageSize": 5})
        assert history.json()["data"]["pageSize"] == 5
        detail = client.get(f"{base}/pr_test")
        assert detail.json()["data"]["studentId"] == "stu"


def test_current_returns_resumable_paper_and_null_when_absent():
    service = Mock()
    service.current.return_value = {
        "practice_id": "pr_resume",
        "student_id": "stu",
        "session_type": "practice",
        "status": "in_progress",
    }
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/practice")
    app.dependency_overrides[get_practice_service] = lambda: service
    app.dependency_overrides[get_practice_identity] = lambda: PracticeIdentity("stu")
    base = "/api/v1/practice"
    with TestClient(app) as client:
        response = client.get(f"{base}/current", params={"studentId": "stu", "sessionType": "practice"})
        assert response.status_code == 200
        assert response.json()["data"]["practiceId"] == "pr_resume"
        service.current.assert_called_once_with("stu", "practice")
        service.current.return_value = None
        empty = client.get(f"{base}/current", params={"studentId": "stu", "sessionType": "practice"})
        assert empty.status_code == 200
        assert empty.json()["data"] is None


def test_pending_reports_paper_or_queued_generation():
    service = Mock()
    tasks = Mock()
    service.pending.return_value = False
    tasks.current_generation.return_value = None
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/practice")
    app.dependency_overrides[get_practice_service] = lambda: service
    app.dependency_overrides[get_practice_tasks] = lambda: tasks
    app.dependency_overrides[get_practice_identity] = lambda: PracticeIdentity("stu")
    base = "/api/v1/practice"
    params = {"studentId": "stu", "sessionType": "chapter_exam"}
    with TestClient(app) as client:
        empty = client.get(f"{base}/pending", params=params)
        assert empty.status_code == 200 and empty.json()["data"]["hasPending"] is False
        service.pending.return_value = True
        assert client.get(f"{base}/pending", params=params).json()["data"]["hasPending"] is True
        service.pending.return_value = False
        tasks.current_generation.return_value = {"id": "task"}
        assert client.get(f"{base}/pending", params=params).json()["data"]["hasPending"] is True


def test_enqueue_start_returns_resumed_paper_without_creating_task():
    service = Mock()
    service.start.return_value = {
        "practice_id": "pr_resume",
        "session_type": "practice",
        "questions": [],
    }
    tasks = Mock()
    tasks.read.side_effect = NotFoundException()
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/practice")
    app.dependency_overrides[get_practice_identity] = lambda: PracticeIdentity("stu")
    app.dependency_overrides[get_practice_service] = lambda: service
    app.dependency_overrides[get_practice_tasks] = lambda: tasks
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/practice/jobs/start",
            headers={"Idempotency-Key": str(uuid4())},
            json={"studentId": "stu", "courseId": "course"},
        )
        assert response.status_code == 202
        data = response.json()["data"]
        assert data["status"] == "succeeded"
        assert data["result"]["practiceId"] == "pr_resume"
    tasks.enqueue.assert_not_called()


def test_client_student_id_cannot_replace_authentication(monkeypatch):
    monkeypatch.delenv("MBZ_LOCAL_PRACTICE_STUDENT", raising=False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix="/api/v1/practice")
    service = Mock()
    app.dependency_overrides[get_practice_service] = lambda: service
    base = "/api/v1/practice"
    headers = {"X-Student-Id": "stu"}
    with TestClient(app) as client:
        assert (
            client.get(f"{base}/available-videos?studentId=stu&courseId=course", headers=headers).status_code
            == 401
        )
        assert client.get(f"{base}/history?studentId=stu", headers=headers).status_code == 401
        assert client.get(f"{base}/pr_test", headers=headers).status_code == 401
        assert (
            client.post(f"{base}/submit", headers=headers, json={"practiceId": "pr_test"}).status_code == 401
        )
        for path in ("start", "chapter-exam"):
            response = client.post(
                f"{base}/{path}", headers=headers,
                json={"studentId": "stu", "courseId": "course", "chapterId": "chapter"},
            )
            assert response.status_code == 401
    assert not service.mock_calls
