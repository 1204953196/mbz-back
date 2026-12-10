"""组长在 api.main 挂载的营销路由入口。

D1 契约冻结记录：POST /api/v1/sales/chat。
组员2 交付真实实现后，组长在此把占位路由替换为域路由（路由聚合位）。
"""

from contexts.sales_assistant.interface.routes import router

OWNER = "组员2（sales_assistant）"
__all__ = ["OWNER", "router"]
