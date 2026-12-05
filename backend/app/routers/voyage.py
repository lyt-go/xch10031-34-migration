"""航次迁移路由：迁移扫描/回执、关联补证、旧链接查证、接报档案与航空核实派核。

路由刻意拆成两组：
- ``/api/voyage-migration/*``：迁移工作台全部能力；
- ``/api/fire-report/{fire_id}/*``：从火情档案侧发起的接报补记与航空线索核实。
业务判断全部在 ``app.services.voyage_migration``，路由只做参数搬运。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.services.voyage_migration import voyage_service

router = APIRouter(prefix="/api/voyage-migration", tags=["航次迁移"])
fire_router = APIRouter(prefix="/api/fire-report", tags=["火情航空核实"])


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


# ---------------------------------------------------------------- 迁移总览
@router.get("/state")
def migration_state() -> dict[str, Any]:
    return voyage_service.state()


@router.get("/dashboard/aviation")
def dashboard_aviation() -> dict[str, Any]:
    return voyage_service.dashboard_aviation()


# ---------------------------------------------------------------- 迁移执行
@router.post("/scan")
async def migration_scan(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    actor = str(body.get("actor") or body.get("operator") or "迁移管理员")
    return voyage_service.scan(actor=actor, remark=body.get("remark"))


@router.post("/apply")
async def migration_apply(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    actor = str(body.get("actor") or body.get("operator") or "迁移管理员")
    return voyage_service.apply(actor=actor, remark=body.get("remark"))


@router.post("/migrate")
@router.post("/run")
async def migration_run(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    actor = str(body.get("actor") or body.get("operator") or "迁移管理员")
    return voyage_service.migrate(actor=actor, remark=body.get("remark"))


@router.post("/switch")
async def switch_window(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    open_flag = bool(body.get("open", body.get("switch_open", True)))
    actor = str(body.get("actor") or "值守席")
    return voyage_service.set_switch(open_flag, actor=actor, remark=body.get("remark"))


# ---------------------------------------------------------------- 迁移关联
@router.get("/links")
def list_links(
    status: str | None = None,
    old_ref: str | None = None,
    unit: str | None = None,
    fire_report_id: int | None = None,
) -> dict[str, Any]:
    items = voyage_service.list_links(
        status=status, old_ref=old_ref, unit=unit, fire_report_id=fire_report_id
    )
    return {"items": items, "total": len(items)}


@router.get("/links/{link_id}")
def get_link(link_id: str) -> dict[str, Any]:
    detail = voyage_service.get_link(link_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"航次迁移关联 {link_id} 不存在")
    return detail


@router.post("/links")
async def create_link(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.add_association(body, actor=body.get("actor"))


@router.post("/associations")
async def add_association(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.add_association(body, actor=body.get("actor"))


@router.post("/links/{link_id}/evidence")
async def add_evidence(link_id: str, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.add_evidence(link_id, body, actor=body.get("actor"))


@router.post("/links/{link_id}/confirm")
async def confirm_link(link_id: str, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.confirm_link(link_id, body, actor=body.get("actor"))


# ---------------------------------------------------------------- 回执/凭条/档案
@router.get("/receipts")
def list_receipts() -> dict[str, Any]:
    items = voyage_service.list_receipts()
    return {"items": items, "total": len(items)}


@router.get("/receipts/{receipt_id}")
def get_receipt(receipt_id: str) -> dict[str, Any]:
    receipt = voyage_service.get_receipt(receipt_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail=f"航次迁移回执 {receipt_id} 不存在")
    links = [l for l in voyage_service.list_links() if l.get("receipt_id") == receipt_id]
    return {"receipt": receipt, "links": links}


@router.get("/verifications")
def list_verifications(fire_report_id: int | None = None) -> dict[str, Any]:
    items = voyage_service.list_verifications(fire_report_id)
    return {"items": items, "total": len(items)}


@router.get("/verifications/{request_id}")
def get_verification(request_id: str) -> dict[str, Any]:
    item = voyage_service.get_verification(request_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"核实请求 {request_id} 不存在")
    return item


@router.get("/receptions")
def list_receptions(fire_report_id: int | None = None) -> dict[str, Any]:
    items = voyage_service.list_receptions(fire_report_id)
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- 旧链接查证
@router.get("/old-link/resolve")
def resolve_old_link(
    old_ref: str,
    fire_report_id: int | None = None,
    unit: str | None = None,
) -> dict[str, Any]:
    return voyage_service.resolve_old_ref(old_ref, fire_report_id=fire_report_id, unit=unit)


# ---------------------------------------------------------------- 火情侧接口
@fire_router.get("/{fire_id:int}/reception")
def get_fire_reception(fire_id: int) -> dict[str, Any]:
    entries = voyage_service.list_receptions(fire_id)
    original = next((r for r in entries if r.get("kind") == "原始接报"), None)
    return {
        "fire_report_id": fire_id,
        "fire_code": f"FR-{fire_id:03d}",
        "original_receiver": (original or {}).get("接报员", ""),
        "original_entry": original,
        "items": entries,
        "total": len(entries),
    }


@fire_router.post("/{fire_id:int}/reception")
async def append_fire_reception(fire_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.append_reception(fire_id, body, actor=body.get("actor"))


@fire_router.post("/{fire_id:int}/aviation-verify")
async def fire_aviation_verify(fire_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    return voyage_service.initiate_verification(fire_id, body, actor=body.get("actor"))
