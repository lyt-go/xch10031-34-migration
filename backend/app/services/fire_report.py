"""火情报告领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.voyage_migration import voyage_service


class FireReportService(BaseModuleService):
    MODULE = "fire_report"
    ENTITY = "火情档案"
    OPERATION_TERM = "接报登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["发现时间", "火点位置", "火势描述", "过火面积", "蔓延方向", "报告人", "接报时间", "备注说明"]
    REQUIRED_FIELDS = ["发现时间", "火点位置", "火势描述"]
    STATUS_ORDER = ["新接报", "核实中", "已确认", "已排除", "误报"]
    ACTION_RULES = {"接报登记": "核实中", "派员核实": "已确认", "确认火情": "已排除", "排除火情": "误报"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        """火情页上的“发起航空核实”走航次迁移闸门，其余动作走通用状态流转。

        自定义动作不在 fire_report 事务内执行，避免与迁移聚合的写事务嵌套；
        办理人缺省时由迁移服务按原接报档案识别为原接报员（张守山）。
        """
        if action == "发起航空核实":
            body: dict[str, Any] = {}
            if payload is not None:
                remark = getattr(payload, "remark", None)
                if remark:
                    body["remark"] = remark
            result = voyage_service.initiate_verification(entry_id, body)
            if result.get("ok"):
                slip = result.get("verification") or {}
                return slip or {"id": entry_id}, result.get("message", "航空线索核实已发起")
            return None, result.get("message", "航空线索核实未能发起")
        return super().run_action(entry_id, action, payload)
