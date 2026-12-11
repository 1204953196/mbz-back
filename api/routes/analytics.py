"""组长在 api.main 挂载的学情路由入口。

业务实现位于 contexts/learning_analytics/interface，本文件只负责向公共
路由聚合层导出同一个 router，避免 api/main.py 直接依赖业务模块细节。
"""

from contexts.learning_analytics.interface.routes import router

OWNER = "组员4（learning_analytics）"
__all__ = ["OWNER", "router"]
