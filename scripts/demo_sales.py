"""在独立 MySQL 8 演示库上启动营销 FastAPI 演示，并按会话回查脱敏结果。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from getpass import getpass

from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError, OperationalError

from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult

DEMO_INTENTS = {
    "我想了解 Go 后端": "course_intro",
    "报名流程是怎样的？缴费后怎么安排？": "enrollment_faq",
    "可以开发票吗？": "enrollment_faq",
    "课程适合零基础吗？": "study_faq",
    "想预约境外线下统考考位，具体怎么安排？": "enrollment_faq",
}
DEMO_PHONE = "12345678901"
DEMO_WECHAT = "demo_contact_01"


class DemoLLM(FakeLLMAdapter):
    """只为文档中的演示输入提供可复现的模型结果。"""

    def chat(
        self, messages: list[dict], *, temperature: float = 0.7,
        max_tokens: int | None = None, response_format: str | None = None,
    ) -> LLMResult:
        task, text = (item["content"] for item in messages)
        result: dict[str, str | None] = {}
        if task.startswith("识别本轮售前意图"):
            message = json.loads(text)["message"]
            intent = DEMO_INTENTS.get(message, "direction_guide")
            if message.startswith("我同意老师联系我，"):
                intent = "lead_capture"
            result = {"intent": intent}
        elif task.startswith("从本轮真实课程"):
            result = {"reply": json.loads(text)[0]}
        elif task.startswith("从给定 FAQ"):
            result = {"reply": text.partition("\n")[2]}
        elif task.startswith("只抽取本轮用户"):
            result = {
                "phone": DEMO_PHONE if f"手机号：{DEMO_PHONE}" in text else None,
                "wechat": DEMO_WECHAT if f"微信号：{DEMO_WECHAT}" in text else None,
                "intentSubject": "Go 后端" if "Go 后端" in text else None,
                "intentPosition": None,
                "remark": None,
            }

        self.set_responses([json.dumps(result, ensure_ascii=False)])
        return super().chat(
            messages, temperature=temperature, max_tokens=max_tokens, response_format=response_format,
        )


def _demo_model() -> FakeLLMAdapter:
    return DemoLLM()


def configure_demo(*, create_missing: bool = False) -> None:
    """只连接专用演示库，交互模式仅访问本机 MySQL。"""
    url = os.environ.get("SALES_DEMO_DATABASE_URL", "")
    if url:
        try:
            target = make_url(url)
        except (ArgumentError, ValueError):
            raise SystemExit("SALES_DEMO_DATABASE_URL 格式错误，请核对连接串。") from None
    elif sys.stdin.isatty():
        print("连接本机 MySQL 8 的 mbz_sales_demo 演示库。")
        port = input("MySQL 端口 [3306]：").strip() or "3306"
        if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
            raise SystemExit("MySQL 端口须为 1 至 65535 的整数。")
        user = input("MySQL 用户名：").strip()
        if not user:
            raise SystemExit("请填写本机 MySQL 用户名。")
        target = URL.create("mysql+pymysql", user, getpass("MySQL 密码（输入时不显示）："),
                            "127.0.0.1", int(port), "mbz_sales_demo", query={"charset": "utf8mb4"})
    else:
        raise SystemExit("请在 PowerShell 交互运行，或设置 SALES_DEMO_DATABASE_URL 指向 mbz_sales_demo。")
    if target.get_backend_name() != "mysql" or target.database != "mbz_sales_demo":
        raise SystemExit("仅接受 MySQL 的 mbz_sales_demo 专用演示库。")

    engine = create_engine(target)
    try:
        with engine.connect():
            pass
    except OperationalError as exc:
        code = exc.orig.args[0]
        if code != 1049 or not create_missing:
            raise SystemExit(
                f"MySQL 连接失败（{code}），请检查服务、账号及 mbz_sales_demo 的权限。"
            ) from None
        server = create_engine(target._replace(database=None))
        try:
            with server.begin() as conn:
                conn.exec_driver_sql("CREATE DATABASE IF NOT EXISTS mbz_sales_demo "
                                     "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
        except OperationalError as err:
            raise SystemExit(
                f"创建 mbz_sales_demo 失败（{err.orig.args[0]}），请让管理员创建并授权。"
            ) from None
        finally:
            server.dispose()
    finally:
        engine.dispose()
    os.environ.update(
        DATABASE_URL=target.render_as_string(hide_password=False), APP_ENV="dev", API_PREFIX="/api/v1",
        LLM_PROVIDER="fake", CORS_ORIGINS="http://127.0.0.1:5173",
    )
    from shared.infrastructure.config import get_settings
    get_settings.cache_clear()


def serve() -> None:
    """迁移、导入种子并启动仅监听回环地址的营销演示 API。"""
    configure_demo(create_missing=True)
    import uvicorn
    from alembic.config import Config

    from alembic import command
    from api.dependencies import get_llm
    from api.main import app
    from scripts.seed_data import seed
    from shared.infrastructure.db.session import get_session_factory

    command.upgrade(Config("alembic.ini"), "head")
    with get_session_factory()() as session:
        counts = seed(session)
    app.dependency_overrides[get_llm] = _demo_model
    print(f"MySQL: mbz_sales_demo | 种子课程: {counts['courses']} | 模型: 离线演示桩", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=8000)


def verify(conversation_id: str, lead_id: str, turns: int) -> None:
    """只读核对游客归属、营销问答顺序和本地 VIP 桩回执。"""
    if turns < 1 or not re.fullmatch(r"conv_[0-9a-f]{12}", conversation_id):
        raise SystemExit("请提供有效的会话 ID 和正整数轮数。")
    if not re.fullmatch(r"lead_[0-9a-f]{12}", lead_id):
        raise SystemExit("请提供有效的线索 ID。")

    configure_demo()
    from shared.infrastructure.db.models import Lead, SalesMessage
    from shared.infrastructure.db.session import get_session_factory

    with get_session_factory()() as session:
        messages = session.execute(
            select(SalesMessage.role, SalesMessage.user_id)
            .where(SalesMessage.conversation_id == conversation_id)
            .order_by(SalesMessage.created_at, SalesMessage.id)
        ).all()
        leads = session.execute(
            select(Lead.id, Lead.student_id, Lead.channel, Lead.status, Lead.vip_reported)
            .where(Lead.conversation_id == conversation_id)
        ).all()

    if messages != [("user", None), ("assistant", None)] * turns:
        raise SystemExit("营销问答轮数、角色顺序或游客归属不符合预期。")
    if leads != [(lead_id, None, "web", "new", 1)]:
        raise SystemExit("线索 ID、去重结果、游客归属或 VIP 桩回执不符合预期。")

    print(json.dumps({
        "conversationId": conversation_id,
        "table": "sales_messages",
        "turns": turns,
        "messageCount": len(messages),
        "userId": None,
        "leadId": lead_id,
        "leadCount": len(leads),
        "channel": "web",
        "status": "new",
        "vipReported": True,
    }, ensure_ascii=False))


def main() -> None:
    """解析演示启动或回查参数。"""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve", help="用独立 MySQL 演示库 启动本地营销 API")
    check = commands.add_parser("verify", help="回查演示会话和线索")
    check.add_argument("conversation_id")
    check.add_argument("lead_id")
    check.add_argument("--turns", type=int, required=True)
    args = parser.parse_args()
    if args.command == "serve":
        serve()
    else:
        verify(args.conversation_id, args.lead_id, args.turns)


if __name__ == "__main__":
    main()
