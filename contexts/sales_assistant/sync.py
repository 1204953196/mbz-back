"""按需核对官网简介、同步销售索引；正常问答不访问官网。"""

import argparse
import os
import re
from html import unescape
from pathlib import Path

import httpx
from sqlalchemy import select

from contexts.sales_assistant.infrastructure.milvus import COLLECTIONS, get_sales_vectors
from shared.infrastructure.db.models.courses import Course
from shared.infrastructure.db.session import get_session_factory

_CATALOG = "https://www.mbz-edu.cn/eduservice/coursefront/getFrontCourseList"


def official_intros(client: httpx.Client) -> dict[str, tuple[str, str]]:
    """只取公开目录，不读取已购课程、价格、账号或登录令牌。"""
    entries = {}
    page = 1
    while True:
        response = client.post(f"{_CATALOG}/{page}/100/undefined", json={})
        response.raise_for_status()
        result = response.json()
        data = result.get("data") or {}
        if result.get("code") != 20000 or not data.get("items"):
            raise ValueError("官网公开课程列表返回异常")
        for item in data["items"]:
            course_id = str(item.get("id") or "")
            name = (item.get("title") or "").strip()
            intro = unescape(re.sub(r"<[^>]*>", "", item.get("description") or "")).strip()
            if not course_id or course_id in entries or not name or not intro:
                raise ValueError("官网课程 ID 重复或课程资料缺失")
            entries[course_id] = (name, intro)
        if page >= int(data["pages"]):
            if len(entries) != int(data["total"]):
                raise ValueError("官网分页总数不匹配")
            return entries
        page += 1


def check_intros(session, entries: dict[str, tuple[str, str]]) -> int:
    query = select(Course).where(Course.id.in_(entries))
    saved = {course.id: course for course in session.scalars(query)}
    different = []
    for course_id, (name, intro) in entries.items():
        row = saved.get(course_id)
        if not row or row.name != name or "".join((row.intro or "").split()) != "".join(intro.split()):
            different.append(course_id)
    if different:
        raise ValueError(f"请核对 MySQL 课程同步结果，未覆盖原数据，差异 ID：{different}")
    return len(entries)


def synchronize(check_online: bool) -> None:
    sessions = get_session_factory()
    if check_online:
        with httpx.Client(timeout=20) as client:
            entries = official_intros(client)
        with sessions() as session:
            print(f"官网与 MySQL 一致：{check_intros(session, entries)} 门")
    for collection in COLLECTIONS:
        snapshot = get_sales_vectors().sync(collection)
        if snapshot:
            print(f"{snapshot.collection}：{snapshot.count} 条向量，版本 {snapshot.revision}")
        elif collection == "sales_kb":
            print("sales_kb：没有生效的非空销售资料版本")
        else:
            raise RuntimeError(f"{collection} 没有可用语料，请先核对种子数据")


def serve_demo(port: int, check_online: bool) -> None:
    """隔离验收入口，不重用或重启正在服务的团队库和旧演示库。"""
    import uvicorn
    from alembic.config import Config

    from alembic import command
    from scripts.sales_assistant import create_app
    from scripts.sales_local_mysql import private_mysql
    from scripts.seed_data import prepare_sales_catalog
    from shared.infrastructure.config import get_settings

    home = Path(__file__).resolve().parent / ".sales-local"
    with private_mysql(home) as target:
        os.environ.update(DATABASE_URL=target.render_as_string(hide_password=False),
                          COURSE_API_MODE="local", LLM_PROVIDER="fake")
        get_settings.cache_clear()
        command.upgrade(Config("alembic.ini"), "head")
        with get_session_factory()() as session:
            prepare_sales_catalog(session)
        synchronize(check_online)
        print(f"本机离线验收：http://127.0.0.1:{port}/assistant/", flush=True)
        uvicorn.run(create_app(), host="127.0.0.1", port=port)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-online", action="store_true", help="额外核对官网公开课程与 MySQL 简介")
    parser.add_argument("--demo-port", type=int, metavar="PORT", help="用隔离 MySQL 启动离线咨询页")
    args = parser.parse_args()
    if args.demo_port is not None:
        if not 1 <= args.demo_port <= 65535:
            parser.error("端口范围为 1 至 65535")
        serve_demo(args.demo_port, args.check_online)
    else:
        synchronize(args.check_online)


if __name__ == "__main__":
    main()
