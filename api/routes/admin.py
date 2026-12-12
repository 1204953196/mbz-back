"""组长在 api.main 挂载的后台路由入口。

D-18：后台管理上下文 admin_console 交付后，组长在此把路由聚合到 /api/v1/admin。
"""

from contexts.admin_console.interface.routes import router

OWNER = "后台实现方（admin_console）"
__all__ = ["OWNER", "router"]
