"""独立运行营销客服网页、API 和本地 MySQL。"""

import argparse
import errno
import os
import socket
from contextlib import ExitStack, closing
from pathlib import Path

import uvicorn
from alembic.config import Config
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from alembic import command
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from contexts.sales_assistant.interface.dependencies import get_courses
from scripts.demo_sales import configure_demo
from shared.infrastructure.config import get_settings

ROOT = Path(__file__).resolve().parents[1]
_HOST = "127.0.0.1"
_DEFAULT_PORT = 8012


test_catalog = APIRouter()


@test_catalog.get("/assistant/catalog", include_in_schema=False)
def catalog(courses=Depends(get_courses)):
    return courses.get_all_subject()


def create_app(*, online: bool | None = None) -> FastAPI:
    from api.handlers import register_exception_handlers
    from api.routes import health
    from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
    from contexts.sales_assistant.interface.dependencies import (
        get_language,
        get_sales_kb,
        get_sales_llm,
        sales_lifespan,
    )
    from contexts.sales_assistant.interface.routes import router
    from shared.infrastructure.llm.factory import get_llm
    from shared.infrastructure.observability.tracing import TraceIdMiddleware

    app = FastAPI(title="码帮智 · 课程咨询", lifespan=sales_lifespan)
    app.add_middleware(TraceIdMiddleware)
    register_exception_handlers(app)
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(router, prefix="/api/v1/sales")
    if online is not None and online != (get_settings().llm_provider == "deepseek"):
        def explicit_model():
            if online:
                with closing(get_llm(provider="deepseek", thinking=False)) as model:
                    yield model
            else:
                yield OfflineSalesModel()

        def language(llm=Depends(get_sales_llm), courses=Depends(get_courses), kb=Depends(get_sales_kb)):
            return CustomerLanguage(llm, load_questions(), courses=courses, kb=kb, model_routing=online)

        app.dependency_overrides[get_sales_llm] = explicit_model
        app.dependency_overrides[get_language] = language

    app.include_router(test_catalog)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/assistant/")

    web = StaticFiles(directory=ROOT / "tools" / "sales-smoke", html=True)
    app.mount("/assistant", web, name="assistant")
    return app


def bind_web_port(listener: socket.socket, port: int | None) -> int:
    """保留监听端口，默认端口不可用时由系统分配空闲端口。"""
    if os.name == "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind((_HOST, _DEFAULT_PORT if port is None else port))
    except OSError as error:
        if port is not None or (error.errno != errno.EADDRINUSE and not isinstance(error, PermissionError)):
            raise
        listener.bind((_HOST, 0))
    return listener.getsockname()[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--port", type=int, choices=range(1, 65536), metavar="PORT",
        help="固定网页端口，省略时优先使用 8012，被占用时自动换端口",
    )
    parser.add_argument("--existing-mysql", action="store_true", help="使用已有的 mbz_sales_demo 演示库")
    parser.add_argument("--deepseek", action="store_true", help="启用真实模型判断，需配置 DEEPSEEK_API_KEY")
    args = parser.parse_args()
    os.chdir(ROOT)
    from scripts.sales_local_mysql import local_mysql_home, private_mysql
    from scripts.seed_data import prepare_sales_catalog
    from shared.infrastructure.db.session import get_session_factory
    from shared.infrastructure.llm.factory import close_llm_cache

    settings = get_settings()
    provider = "deepseek" if args.deepseek else settings.llm_provider
    if provider == "deepseek" and not settings.deepseek_api_key:
        parser.exit(2, "启用 DeepSeek 需要在本机配置 DEEPSEEK_API_KEY。\n")
    with ExitStack() as stack:
        listener = stack.enter_context(socket.socket())
        try:
            port = bind_web_port(listener, args.port)
        except OSError as error:
            parser.error(f"无法监听网页端口（{error}）。可用 --port 指定其他端口。")
        if args.port is None and port != _DEFAULT_PORT:
            print(f"端口 {_DEFAULT_PORT} 不可用，改用 {port}。", flush=True)

        if args.existing_mysql:
            configure_demo(create_missing=True)
        else:
            target = stack.enter_context(private_mysql(local_mysql_home(ROOT)))
            os.environ["DATABASE_URL"] = target.render_as_string(hide_password=False)
        os.environ.update(LLM_PROVIDER=provider, API_PREFIX="/api/v1")
        get_settings.cache_clear()
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        with get_session_factory()() as session:
            prepare_sales_catalog(session)
        stack.callback(close_llm_cache)
        app = create_app()
        server = uvicorn.Server(uvicorn.Config(app, host=_HOST, port=port, workers=1))
        print(f"课程咨询网页 http://{_HOST}:{port}/assistant/", flush=True)
        print(f"咨询模式：{settings.llm_model if provider == 'deepseek' else '本地问答'}", flush=True)
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
