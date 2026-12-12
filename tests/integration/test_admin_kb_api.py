"""后台资料库接口契约测试（登录门禁 + multipart 字段名 + 越权拦截）。

回归背景一：上传接口的 multipart 字段曾写成 snake_case（kb_type / course_id / chapter_id），
与冻结契约（02 文档 §6.5：file / kbType / title / courseId / chapterId）和前端不一致，
前端上传直接 400「请求参数不合法」。这里用 OpenAPI 把字段名钉死。

回归背景二：PATCH /kb/documents/{id} 曾先改数据、后校验库权限，
越权请求会产生副作用。这里用「403 且数据不变」钉住「先校验再改」。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def _upload_form_properties() -> dict:
    """上传接口的 multipart 表单字段。"""
    schema = client.get("/openapi.json").json()
    body = schema["paths"]["/api/v1/admin/kb/documents"]["post"]["requestBody"]
    form = body["content"]["multipart/form-data"]["schema"]
    if "$ref" in form:
        name = form["$ref"].rsplit("/", 1)[-1]
        form = schema["components"]["schemas"][name]
    return form["properties"]


def test_upload_form_field_names_are_camel_case():
    """multipart 字段名固定：file / kbType / title / courseId / chapterId。"""
    props = _upload_form_properties()
    assert set(props) == {"file", "kbType", "title", "courseId", "chapterId"}


def test_upload_requires_admin_token():
    """未带令牌的上传必须被后端挡住：前端菜单过滤只是体验，权限判断在后端。"""
    response = client.post(
        "/api/v1/admin/kb/documents",
        files={"file": ("a.md", b"# x", "text/markdown")},
        data={"kbType": "sales", "title": "t"},
    )
    assert response.status_code == 401
    assert response.json()["code"] == 40100


def test_update_document_rejects_unauthorized_admin_without_side_effect():
    """越权改资料：403，且数据一个字都不能动。

    账号只授了 kb.teaching，却去改 sales 库的资料 —— 必须被拦下，
    且拦下时不能留下任何副作用（标题/启停位都不许变）。
    """
    from contexts.admin_console.infrastructure.passwords import Pbkdf2PasswordHasher
    from shared.common.util.id_util import new_admin_id, new_kb_document_id
    from shared.infrastructure.db.models.admin import AdminUser
    from shared.infrastructure.db.models.kb import KbDocument
    from shared.infrastructure.db.session import get_session_factory

    admin_id = new_admin_id()
    document_id = new_kb_document_id()
    hasher = Pbkdf2PasswordHasher()
    factory = get_session_factory()

    with factory() as session:
        session.add(
            AdminUser(
                id=admin_id,
                username="kb_scope_admin",
                password_hash=hasher.hash("Passw0rd!"),
                display_name="越权测试账号",
                permissions=["kb.teaching"],
                is_active=True,
            )
        )
        session.add(
            KbDocument(
                id=document_id,
                kb_type="sales",
                title="原始标题",
                file_name="a.md",
                file_ext="md",
                file_size=3,
                storage_path="data/kb/uploads/sales/a.md",
                page_count=0,
                chunk_count=0,
                status="published",
                is_enabled=True,
            )
        )
        session.commit()

    try:
        login = client.post(
            "/api/v1/admin/auth/login",
            json={"username": "kb_scope_admin", "password": "Passw0rd!"},
        )
        assert login.status_code == 200, login.text
        token = login.json()["data"]["token"]

        response = client.patch(
            f"/api/v1/admin/kb/documents/{document_id}",
            headers={"X-Admin-Token": token},
            json={"title": "被改掉的标题"},
        )
        assert response.status_code == 403, response.text

        with factory() as session:
            row = session.get(KbDocument, document_id)
            assert row is not None
            assert row.title == "原始标题", "越权请求不能留下任何副作用"
    finally:
        with factory() as session:
            session.query(KbDocument).filter(KbDocument.id == document_id).delete()
            session.query(AdminUser).filter(AdminUser.id == admin_id).delete()
            session.commit()


def _login(username: str) -> str:
    """登录拿令牌。"""
    response = client.post(
        "/api/v1/admin/auth/login",
        json={"username": username, "password": "Passw0rd!"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["data"]["token"])


def _make_admin(admin_id: str, username: str, permissions: list[str]) -> None:
    """造一个测试账号。"""
    from contexts.admin_console.infrastructure.passwords import Pbkdf2PasswordHasher
    from shared.infrastructure.db.models.admin import AdminUser
    from shared.infrastructure.db.session import get_session_factory

    hasher = Pbkdf2PasswordHasher()
    with get_session_factory()() as session:
        session.add(
            AdminUser(
                id=admin_id,
                username=username,
                password_hash=hasher.hash("Passw0rd!"),
                display_name="权限测试账号",
                permissions=list(permissions),
                is_active=True,
            )
        )
        session.commit()


def test_task_progress_is_scoped_to_the_library_permission():
    """任务按库隔离：只有 kb.sales 的人不能查助教库的任务进度。

    回归背景：GET /kb/tasks/{taskId} 曾完全没有权限校验，
    任何登录账号都能查别的库的任务状态。
    """
    from shared.common.util.id_util import new_admin_id
    from shared.infrastructure.db.models.kb import KbChunk, KbDocument
    from shared.infrastructure.db.session import get_session_factory

    all_admin = new_admin_id()
    sales_admin = new_admin_id()
    _make_admin(all_admin, "kb_task_all", ["kb.sales", "kb.teaching"])
    _make_admin(sales_admin, "kb_task_sales", ["kb.sales"])
    factory = get_session_factory()
    document_id = None
    try:
        token = _login("kb_task_all")
        upload = client.post(
            "/api/v1/admin/kb/documents",
            headers={"X-Admin-Token": token},
            files={
                "file": (
                    "权限测试.md",
                    "# 标题\n\n正文内容。".encode(),
                    "text/markdown",
                )
            },
            data={"kbType": "teaching", "title": "权限测试资料"},
        )
        assert upload.status_code == 200, upload.text
        document_id = str(upload.json()["data"]["documentId"])
        task_id = str(upload.json()["data"]["taskId"])

        forbidden = client.get(
            f"/api/v1/admin/kb/tasks/{task_id}",
            headers={"X-Admin-Token": _login("kb_task_sales")},
        )
        assert forbidden.status_code == 403, forbidden.text

        allowed = client.get(
            f"/api/v1/admin/kb/tasks/{task_id}",
            headers={"X-Admin-Token": token},
        )
        assert allowed.status_code == 200, allowed.text
    finally:
        if document_id:
            with factory() as session:
                row = session.get(KbDocument, document_id)
                if row is not None:
                    from contexts.admin_console.infrastructure.storage import LocalFileStorage

                    path = LocalFileStorage.resolve(str(row.storage_path))
                    if path.exists():
                        path.unlink()
                session.query(KbChunk).filter(KbChunk.document_id == document_id).delete()
                session.query(KbDocument).filter(KbDocument.id == document_id).delete()
                session.commit()


def test_activate_index_requires_the_library_permission(tmp_path):
    """持有 kb.sales 的人不能回滚助教库的索引版本。

    回归背景：激活接口曾用 ANY-of 权限（kb.sales 或 kb.teaching 任一即可），
    营销库管理员能回滚助教库索引。
    """
    from shared.common.util.id_util import new_admin_id, new_kb_index_version_id
    from shared.infrastructure.db.models.kb import KbIndexVersion
    from shared.infrastructure.db.session import get_session_factory

    sales_admin = new_admin_id()
    teaching_admin = new_admin_id()
    version_id = new_kb_index_version_id()
    _make_admin(sales_admin, "kb_act_sales", ["kb.sales"])
    _make_admin(teaching_admin, "kb_act_teaching", ["kb.teaching"])
    factory = get_session_factory()
    # 索引数据必须在位：切换前会校验目标版本的物理索引还在不在，
    # 没有数据的历史版本会被拒绝（见下一个用例）。
    index_dir = tmp_path / "900"
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "manifest.json").write_text(
        json.dumps({"model": "fake-embedder", "dim": 8, "chunkCount": 1}),
        encoding="utf-8",
    )
    try:
        with factory() as session:
            session.add(
                KbIndexVersion(
                    id=version_id,
                    kb_type="teaching",
                    version_no=900,
                    index_dir=str(index_dir),
                    model_name="fake-embedder",
                    dim=8,
                    chunk_count=0,
                    doc_count=0,
                    build_seconds=0.0,
                    is_active=False,
                )
            )
            session.commit()

        forbidden = client.post(
            f"/api/v1/admin/kb/indexes/{version_id}/activate",
            headers={"X-Admin-Token": _login("kb_act_sales")},
        )
        assert forbidden.status_code == 403, forbidden.text

        allowed = client.post(
            f"/api/v1/admin/kb/indexes/{version_id}/activate",
            headers={"X-Admin-Token": _login("kb_act_teaching")},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["data"]["isActive"] is True
    finally:
        with factory() as session:
            session.query(KbIndexVersion).filter(KbIndexVersion.id == version_id).delete()
            session.commit()


def test_activate_index_rejects_version_without_index_data(tmp_path):
    """索引数据已经不在的历史版本：422 拒绝切换，生效版本保持不变。

    底座切到向量库之后，老版本是本地 .npy 建的，向量库里没有对应集合；
    这种版本切过去只会让检索变成空结果，用户看到的却是「切换成功」。
    """
    from shared.common.util.id_util import new_admin_id, new_kb_index_version_id
    from shared.infrastructure.db.models.kb import KbIndexVersion
    from shared.infrastructure.db.session import get_session_factory

    teaching_admin = new_admin_id()
    version_id = new_kb_index_version_id()
    _make_admin(teaching_admin, "kb_act_missing", ["kb.teaching"])
    factory = get_session_factory()
    token = _login("kb_act_missing")
    try:
        with factory() as session:
            session.add(
                KbIndexVersion(
                    id=version_id,
                    kb_type="teaching",
                    version_no=901,
                    index_dir=str(tmp_path / "901"),
                    model_name="fake-embedder",
                    dim=8,
                    chunk_count=0,
                    doc_count=0,
                    build_seconds=0.0,
                    is_active=False,
                )
            )
            session.commit()

        before = client.get(
            "/api/v1/admin/kb/indexes?kbType=teaching",
            headers={"X-Admin-Token": token},
        ).json()["data"]["activeVersionNo"]

        rejected = client.post(
            f"/api/v1/admin/kb/indexes/{version_id}/activate",
            headers={"X-Admin-Token": token},
        )
        assert rejected.status_code == 422, rejected.text
        assert "索引数据不可用" in rejected.json()["message"]

        after = client.get(
            "/api/v1/admin/kb/indexes?kbType=teaching",
            headers={"X-Admin-Token": token},
        ).json()["data"]["activeVersionNo"]
        assert after == before
    finally:
        with factory() as session:
            session.query(KbIndexVersion).filter(KbIndexVersion.id == version_id).delete()
            session.commit()
