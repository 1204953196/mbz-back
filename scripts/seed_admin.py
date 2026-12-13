"""后台管理员账号种子脚本（本地开发用）。

口令来源：优先读环境变量 ADMIN_PASSWORD；没给就用本地开发默认口令
（DEFAULT_ADMIN_PASSWORD，登录页会提示这组默认账号）。
生产部署必须设置 ADMIN_PASSWORD，不要沿用默认口令。

用法：

    python -m scripts.seed_admin --username admin

参数：
    --username      登录名（默认 admin，与 DEFAULT_ADMIN_USERNAME 一致）
    --display-name  展示名（默认 管理员）
    --permissions   权限键，逗号分隔（默认全部 10 个）
    --reset         账号已存在时重置口令与权限
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from contexts.admin_console.domain.constants import (  # noqa: E402
    ADMIN_PERMISSIONS,
    DEFAULT_ADMIN_PASSWORD,
    DEFAULT_ADMIN_USERNAME,
)
from contexts.admin_console.infrastructure.passwords import Pbkdf2PasswordHasher  # noqa: E402
from shared.common.util.id_util import new_admin_id  # noqa: E402
from shared.infrastructure.config import get_settings  # noqa: E402
from shared.infrastructure.db.models.admin import AdminUser  # noqa: E402
from shared.infrastructure.db.session import get_session_factory, init_db  # noqa: E402


def resolve_password(env_password: str | None) -> str:
    """后台初始口令：优先环境变量 ADMIN_PASSWORD，其次本地开发默认口令。

    单独拆成函数是为了能单测：不给环境变量时必须落到默认口令上，
    否则换个环境重新播种就会变成随机口令，交付方拿不到固定账号。
    """
    return (env_password or "").strip() or DEFAULT_ADMIN_PASSWORD

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="写入后台管理员账号")
    parser.add_argument("--username", default=DEFAULT_ADMIN_USERNAME, help="登录名")
    parser.add_argument("--display-name", default="管理员", help="展示名")
    parser.add_argument(
        "--permissions",
        default=",".join(ADMIN_PERMISSIONS),
        help="权限键，逗号分隔（默认全部）",
    )
    parser.add_argument("--reset", action="store_true", help="账号已存在时重置口令与权限")
    args = parser.parse_args(argv)

    env_password = os.getenv("ADMIN_PASSWORD")
    password = resolve_password(env_password)
    permissions = [item.strip() for item in args.permissions.split(",") if item.strip()]

    settings = get_settings()
    init_db(settings.database_url)
    factory = get_session_factory(settings.database_url)
    hasher = Pbkdf2PasswordHasher()

    with factory() as session:
        existing = session.scalar(select(AdminUser).where(AdminUser.username == args.username))
        if existing is not None and not args.reset:
            print(
                f"账号 {args.username} 已存在，未做任何修改。"
                "如需重置口令请加 --reset。"
            )
            return 0
        password_hash = hasher.hash(password)
        if existing is None:
            session.add(
                AdminUser(
                    id=new_admin_id(),
                    username=args.username,
                    password_hash=password_hash,
                    display_name=args.display_name,
                    permissions=permissions,
                    is_active=True,
                )
            )
        else:
            existing.password_hash = password_hash
            existing.display_name = args.display_name
            existing.permissions = permissions
            existing.is_active = True
        session.commit()

    print(f"管理员账号已写入：{args.username}")
    print(f"权限：{', '.join(permissions)}")
    if env_password:
        print("口令来自环境变量 ADMIN_PASSWORD")
    else:
        print(f"口令使用本地开发默认口令：{password}（生产请设置 ADMIN_PASSWORD）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
