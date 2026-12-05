"""航空巡护领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class AerialPatrolService(BaseModuleService):
    MODULE = "aerial_patrol"
    ENTITY = "飞行任务"
    OPERATION_TERM = "制定计划"
    ACTION_HOLD = None
    LIST_FIELDS = ["任务编号", "归属单位", "巡护区域", "飞行路线", "飞行时长", "发现情况", "飞行员", "飞行日期", "备注说明"]
    REQUIRED_FIELDS = ["任务编号", "巡护区域", "飞行路线"]
    STATUS_ORDER = ["计划中", "执行中", "已完成", "发现火情", "已取消"]
    ACTION_RULES = {"制定计划": "执行中", "起飞执行": "已完成", "发现报告": "发现火情", "完成降落": "已取消"}
    NEGATIVE_ACTIONS = []
