"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, dashboard, voyage

# 迁移路由含 /api/voyage-migration 与 /api/fire-report 固定前缀，
# 必须排在通用 /api/{module} 动态路由之前，避免被 entry_id 整型校验抢先拦截。
ROUTERS = [
    dashboard.router,
    voyage.router,
    voyage.fire_router,
    resource.router,
]
