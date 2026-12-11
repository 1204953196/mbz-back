"""独立运行营销客服网页、API 和本地 MySQL。"""

import argparse
import os
from contextlib import ExitStack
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

ROOT = Path(__file__).resolve().parents[1]


test_catalog = APIRouter()


@test_catalog.get("/assistant/catalog", include_in_schema=False)
def catalog(courses=Depends(get_courses)):
    return courses.get_all_subject()


def create_app(*, online: bool = False) -> FastAPI:
    from api.handlers import register_exception_handlers
    from api.routes import health
    from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
    from contexts.sales_assistant.interface.dependencies import get_language, get_sales_llm, sales_lifespan
    from contexts.sales_assistant.interface.routes import router
    from shared.infrastructure.observability.tracing import TraceIdMiddleware

    app = FastAPI(title="码帮智 · 课程咨询", lifespan=sales_lifespan)
    app.add_middleware(TraceIdMiddleware)
    register_exception_handlers(app)
    app.include_router(health.router, prefix="/api/v1")
    app.include_router(router, prefix="/api/v1/sales")
    bank = load_questions()
    if not online:
        # 隐藏测试适配器的构造参数，避免 FastAPI 将它们解析为请求参数。
        app.dependency_overrides[get_sales_llm] = lambda: OfflineSalesModel()

    def language(llm=Depends(get_sales_llm), courses=Depends(get_courses)):
        return CustomerLanguage(llm, bank, courses=courses, model_routing=online)

    app.dependency_overrides[get_language] = language

    app.include_router(test_catalog)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/assistant/")

    web = StaticFiles(directory=ROOT / "tools" / "sales-smoke", html=True)
    app.mount("/assistant", web, name="assistant")
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8012, choices=range(1, 65536), metavar="PORT")
    parser.add_argument("--existing-mysql", action="store_true", help="使用已有的 mbz_sales_demo 演示库")
    parser.add_argument("--deepseek", action="store_true", help="启用真实模型判断，需配置 DEEPSEEK_API_KEY")
    args = parser.parse_args()
    os.chdir(ROOT)
    from scripts.sales_local_mysql import private_mysql
    from scripts.seed_data import seed
    from shared.infrastructure.config import get_settings
    from shared.infrastructure.db.session import get_session_factory
    from shared.infrastructure.llm.factory import close_llm_cache

    if args.deepseek and not get_settings().deepseek_api_key:
        parser.exit(2, "请先配置 DEEPSEEK_API_KEY，或去掉 --deepseek 使用本地问答。\n")
    with ExitStack() as stack:
        if args.existing_mysql:
            configure_demo(create_missing=True)
        else:
            target = stack.enter_context(private_mysql(ROOT / ".sales-local"))
            os.environ["DATABASE_URL"] = target.render_as_string(hide_password=False)
        os.environ.update(LLM_PROVIDER="deepseek" if args.deepseek else "fake", API_PREFIX="/api/v1")
        get_settings.cache_clear()
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        with get_session_factory()() as session:
            seed(session)
        stack.callback(close_llm_cache)
        print(f"课程咨询网页 http://127.0.0.1:{args.port}/assistant/", flush=True)
        uvicorn.run(create_app(online=args.deepseek), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
