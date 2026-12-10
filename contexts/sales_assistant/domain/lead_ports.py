"""营销留资依赖的 VIP 报到端口。"""

from typing import Protocol


class VipReportPort(Protocol):
    def report(self, lead_id: str) -> bool:
        """按已分配的线索 ID 报到，返回是否成功。"""
        ...
