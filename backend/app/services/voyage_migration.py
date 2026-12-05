"""航次迁移领域服务。

把航空巡护存量里的“旧记录编号（航空巡护N号）”与“航次业务号（AERI-xxxx）”
关联起来，签发航次迁移回执与确认批次；火情报告据此定位原始航次并发起航空线索核实。

关键安全口径：
1. 旧数字引用永远锚定火情档案既有的 ``_cross_refs.aerial_patrol`` 原始目标，
   同号但归属不同单位的补报航次只能作为候选并列展示，不得改指。
2. 只有“已确认 + 有迁移回执/补证批次 + 目标唯一”的关联才能生成派核凭条；
   待确认、待核对、缺少单位或无法唯一定位的旧号只保留原值与核对原因。
3. 迁移合并按扫描源 source_id  upsert，切换窗口补报的关联（source_id 为空）
   不会被扫描前旧关系覆盖；迁移与核实均按指纹/去重键幂等。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any

from app.migration_seed import MIGRATION_STORE_KEY
from app.store import store

CONFIRMED = "已确认"
PENDING_CONFIRM = "待确认"
TO_CHECK = "待核对"

DUTY_ROLES = {"接报员", "值守席", "值班长", "指挥长"}

_OLD_REF_RE = re.compile(r"(\d+)")


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def parse_old_ref(value: Any) -> dict[str, Any]:
    """把各种旧引用写法归一化为 {raw, seq, canonical}。

    支持：``航空巡护3号``、``航空巡护#3``、``航空巡护-3``、``#3``、``3``、``3号``。
    航次业务号（AERI-0003）不应走旧号解析，seq 保持 None。
    """
    raw = str(value if value is not None else "").strip()
    if not raw:
        return {"raw": "", "seq": None, "canonical": ""}
    is_old_style = ("航空巡护" in raw) or raw.startswith("#") or raw.endswith("号") or raw.isdigit()
    if not is_old_style:
        return {"raw": raw, "seq": None, "canonical": raw}
    match = _OLD_REF_RE.search(raw)
    if not match:
        return {"raw": raw, "seq": None, "canonical": raw}
    seq = int(match.group(1))
    return {"raw": raw, "seq": seq, "canonical": f"航空巡护{seq}号"}


def _pick(body: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in body and body[key] not in (None, ""):
            return body[key]
    for key in keys:
        if key in body and body[key] == "":
            return body[key]
    return default


class VoyageMigrationService:
    MODULE = MIGRATION_STORE_KEY

    # ------------------------------------------------------------------ 读取
    def doc(self) -> dict[str, Any]:
        doc = store.rows(self.MODULE)
        if isinstance(doc, dict):
            return doc
        # 极端情况下（行缺失）退回种子结构；首次写事务会把完整文档落库。
        from app.migration_seed import build_migration_doc

        return build_migration_doc()

    def state(self) -> dict[str, Any]:
        doc = self.doc()
        links = doc.get("links", [])
        counts: dict[str, int] = {}
        for link in links:
            counts[link.get("status", "未知")] = counts.get(link.get("status", "未知"), 0) + 1
        receipts = doc.get("receipts", [])
        return {
            "ok": True,
            "stage": doc.get("stage", "idle"),
            "switch_open": bool(doc.get("switch_open")),
            "scan": doc.get("scan"),
            "latest_receipt": receipts[-1] if receipts else None,
            "receipt_count": len(receipts),
            "legacy_source_count": len(doc.get("legacy_sources", [])),
            "links_total": len(links),
            "link_counts": counts,
            "verification_count": len(doc.get("verifications", [])),
            "reception_count": len(doc.get("receptions", [])),
            "audit": list(doc.get("audit", []))[-30:],
        }

    def list_links(
        self,
        *,
        status: str | None = None,
        old_ref: str | None = None,
        unit: str | None = None,
        fire_report_id: int | str | None = None,
    ) -> list[dict[str, Any]]:
        links = list(self.doc().get("links", []))
        if status:
            links = [l for l in links if l.get("status") == status]
        if old_ref:
            parsed = parse_old_ref(old_ref)
            links = [
                l for l in links
                if l.get("旧记录编号") == parsed["raw"]
                or l.get("旧记录编号") == parsed["canonical"]
                or (parsed["seq"] is not None and l.get("旧序号") == parsed["seq"])
            ]
        if unit:
            links = [l for l in links if unit.casefold() in str(l.get("归属单位", "")).casefold()]
        if fire_report_id not in (None, ""):
            fid = int(fire_report_id)
            links = [l for l in links if l.get("fire_report_id") == fid]
        return links

    def get_link(self, link_id: str) -> dict[str, Any] | None:
        link = next((l for l in self.doc().get("links", []) if l.get("link_id") == link_id), None)
        if link is None:
            return None
        target = None
        if link.get("target_module") == "aerial_patrol" and link.get("target_id"):
            target = store.find("aerial_patrol", int(link["target_id"]))
        return {"link": link, "target": target}

    def list_receipts(self) -> list[dict[str, Any]]:
        return list(self.doc().get("receipts", []))

    def get_receipt(self, receipt_id: str) -> dict[str, Any] | None:
        return next(
            (r for r in self.doc().get("receipts", []) if r.get("receipt_id") == receipt_id),
            None,
        )

    def list_verifications(self, fire_report_id: int | str | None = None) -> list[dict[str, Any]]:
        items = list(self.doc().get("verifications", []))
        if fire_report_id not in (None, ""):
            fid = int(fire_report_id)
            items = [v for v in items if v.get("fire_report_id") == fid]
        return items

    def get_verification(self, request_id: str) -> dict[str, Any] | None:
        return next(
            (v for v in self.doc().get("verifications", []) if v.get("request_id") == request_id),
            None,
        )

    def list_receptions(self, fire_report_id: int | str | None = None) -> list[dict[str, Any]]:
        items = list(self.doc().get("receptions", []))
        if fire_report_id not in (None, ""):
            fid = int(fire_report_id)
            items = [r for r in items if r.get("fire_report_id") == fid]
        return items

    # ------------------------------------------------------------ 解析/查证
    def _aerial_rows(self) -> list[dict[str, Any]]:
        return list(store.rows("aerial_patrol"))

    def _resolve_source(self, source: dict[str, Any]) -> dict[str, Any]:
        """对一条旧台账源做唯一化匹配，返回 resolution 描述。"""
        rows = self._aerial_rows()
        biz = str(source.get("航次业务号") or "").strip()
        unit = str(source.get("归属单位") or "").strip()
        seq = source.get("旧序号")

        candidates: list[dict[str, Any]] = []
        if biz:
            candidates = [
                r for r in rows
                if str(r.get("任务编号", "")).strip().casefold() == biz.casefold()
            ]
        if not candidates and seq:
            by_id = [r for r in rows if int(r.get("id", 0)) == int(seq)]
            candidates = by_id

        if not candidates:
            missing = []
            if not unit:
                missing.append("归属单位缺失")
            if not biz:
                missing.append("航次业务号缺失")
            reason = (
                f"旧记录编号「{source.get('旧记录编号')}」无法唯一定位："
                + ("、".join(missing) if missing else "现有航空巡护台账无匹配任务")
                + "；请补归属单位、航次业务号或飞行日期/点位后核对，原值保留不改写。"
            )
            return {"status": TO_CHECK, "target_id": None, "reason": reason, "candidates": []}

        if len(candidates) > 1:
            return {
                "status": TO_CHECK,
                "target_id": None,
                "reason": f"旧记录编号「{source.get('旧记录编号')}」匹配到 {len(candidates)} 个航次，存在同号歧义，需核对单位与业务号。",
                "candidates": [r.get("id") for r in candidates],
            }

        target = candidates[0]
        target_unit = str(target.get("归属单位") or "").strip()
        if unit and target_unit and unit != target_unit:
            return {
                "status": TO_CHECK,
                "target_id": None,
                "reason": (
                    f"旧台账单位「{unit}」与航次 {target.get('任务编号')} 登记单位「{target_unit}」不一致，"
                    "不能仅凭旧号映射，需补证核对。"
                ),
                "candidates": [target.get("id")],
            }
        return {
            "status": CONFIRMED,
            "target_id": int(target["id"]),
            "target": target,
            "reason": "",
            "candidates": [int(target["id"])],
        }

    def _links_matching_old_ref(self, doc: dict[str, Any], parsed: dict[str, Any]) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        for link in doc.get("links", []):
            if parsed["seq"] is not None and link.get("旧序号") == parsed["seq"]:
                matches.append(link)
            elif link.get("旧记录编号") in (parsed["raw"], parsed["canonical"]):
                matches.append(link)
        # 去重（同一 link 可能同时被序号与编号命中）
        seen: set[str] = set()
        unique = []
        for link in matches:
            lid = link.get("link_id")
            if lid in seen:
                continue
            seen.add(lid)
            unique.append(link)
        return unique

    def resolve_old_ref(
        self,
        old_ref: str,
        fire_report_id: int | str | None = None,
        unit: str | None = None,
    ) -> dict[str, Any]:
        """旧链接查证：按原目标解析数字引用，绝不把锚定引用改指向同号他单位航次。"""
        doc = self.doc()
        parsed = parse_old_ref(old_ref)
        if not parsed["raw"]:
            return {"ok": False, "reason_code": "EMPTY_REF", "message": "请提供要查证的旧记录编号，如“航空巡护3号”。"}

        fire = None
        anchor_ref_ids: list[int] = []
        anchor = None
        if fire_report_id not in (None, ""):
            fire = store.find("fire_report", int(fire_report_id))
            if fire is not None:
                anchor_ref_ids = [
                    int(x) for x in (fire.get("_cross_refs", {}) or {}).get("aerial_patrol", [])
                    if str(x).isdigit() or isinstance(x, int)
                ]
                anchor = {
                    "fire_report_id": fire.get("id"),
                    "fire_code": f"FR-{int(fire['id']):03d}",
                    "火点位置": fire.get("火点位置"),
                    "aerial_patrol_ids": anchor_ref_ids,
                    "reference_source": "火情档案 _cross_refs.aerial_patrol（看板原链接）",
                }

        matches = self._links_matching_old_ref(doc, parsed)

        # 迁移尚未产生 links 时，回退到旧台账源与当前记录的直接数字引用。
        source_matches = []
        if not matches:
            for src in doc.get("legacy_sources", []):
                sp = parse_old_ref(src.get("旧记录编号"))
                if (parsed["seq"] is not None and src.get("旧序号") == parsed["seq"]) or \
                   src.get("旧记录编号") in (parsed["raw"], parsed["canonical"]):
                    source_matches.append(src)

        primary = None
        resolution = ""
        reason = ""
        protected = False

        anchored = [
            l for l in matches
            if (l.get("target_module") == "aerial_patrol" and l.get("target_id") in anchor_ref_ids)
            or (fire is not None and l.get("fire_report_id") == int(fire["id"]))
        ]
        if anchor is not None:
            confirmed_anchored = [l for l in anchored if l.get("status") == CONFIRMED]
            if confirmed_anchored:
                primary = confirmed_anchored[0]
                resolution = "anchored_original_confirmed"
                protected = True
            elif anchored:
                primary = anchored[0]
                resolution = "anchored_original_unconfirmed"
                reason = primary.get("核对原因") or "原链接关联尚未取得迁移确认"
            elif anchor_ref_ids and parsed["seq"] in anchor_ref_ids:
                # 看板原引用直接指向模块记录 id（迁移前的数字引用原样可查）。
                target = store.find("aerial_patrol", parsed["seq"])
                if target is not None:
                    resolution = "direct_original_record"
                    protected = True
                    return self._trace_payload(
                        parsed, anchor, None, target, matches,
                        resolution, True, "看板原数字引用按原目标记录查证，未经过同号候选改指。",
                        protected=True,
                    )
            else:
                resolution = "anchor_without_link"
                reason = "火情档案原引用目标与该旧号的迁移关联不一致，需人工核对。"
        else:
            confirmed = [l for l in matches if l.get("status") == CONFIRMED]
            distinct_targets = {
                (l.get("归属单位") or "", l.get("target_id")) for l in confirmed
            }
            if len(confirmed) == 1:
                primary = confirmed[0]
                resolution = "unique_confirmed"
            elif len(confirmed) > 1 or len({l.get("归属单位") for l in matches}) > 1:
                resolution = "ambiguous_same_number"
                reason = "同一旧记录编号存在多个归属单位的同号航次，缺少火情锚点时不能唯一判明。"
            elif matches:
                primary = matches[0]
                resolution = "unconfirmed_link"
                reason = primary.get("核对原因") or "同号链接尚未确认，可补证后再派核。"
            elif source_matches:
                src = source_matches[0]
                resolved = self._resolve_source(src)
                if resolved["status"] == CONFIRMED:
                    target = resolved["target"]
                    resolution = "legacy_source_resolved"
                    return self._trace_payload(
                        parsed, None, None, target, matches,
                        resolution, True, "由旧台账源直接匹配到唯一航次。", protected=False,
                    )
                reason = resolved["reason"]
                resolution = "legacy_source_unresolved"

        target = None
        if primary is not None and primary.get("target_module") == "aerial_patrol" and primary.get("target_id"):
            target = store.find("aerial_patrol", int(primary["target_id"]))

        resolved_ok = bool(primary is not None and primary.get("status") == CONFIRMED and target is not None)
        return self._trace_payload(
            parsed, anchor, primary, target, matches,
            resolution, resolved_ok, reason, protected=protected,
        )

    def _trace_payload(
        self,
        parsed: dict[str, Any],
        anchor: dict[str, Any] | None,
        primary: dict[str, Any] | None,
        target: dict[str, Any] | None,
        matches: list[dict[str, Any]],
        resolution: str,
        resolved_ok: bool,
        reason: str,
        protected: bool,
    ) -> dict[str, Any]:
        candidates = [
            {
                "link_id": l.get("link_id"),
                "旧记录编号": l.get("旧记录编号"),
                "归属单位": l.get("归属单位", ""),
                "航次业务号": l.get("航次业务号", ""),
                "status": l.get("status"),
                "target_id": l.get("target_id"),
                "target_任务编号": l.get("target_任务编号"),
                "确认批次": l.get("确认批次", ""),
                "receipt_id": l.get("receipt_id", ""),
                "核对原因": l.get("核对原因", ""),
                "来源": l.get("来源"),
            }
            for l in matches
        ]
        other_same_number = [
            c for c in candidates
            if primary is None or c["link_id"] != primary.get("link_id")
        ]
        target_unit = ""
        if target is not None:
            target_unit = target.get("归属单位", "") or ""
        if not target_unit and primary is not None:
            target_unit = primary.get("归属单位", "") or ""
        ref_label = (primary or {}).get("旧记录编号") or parsed["canonical"] or parsed["raw"]
        if target is not None:
            message = f"原链接可追：{ref_label} → {target.get('任务编号')}（{target_unit}）"
        else:
            message = f"原链接可追：{ref_label}（尚未定位到唯一航次）"
        return {
            "ok": True,
            "query": parsed["raw"],
            "parsed": parsed,
            "anchor": anchor,
            "resolved": resolved_ok,
            "resolution": resolution,
            "reason": reason,
            "message": message if resolved_ok else (reason or "旧号暂不能唯一定位，已保留原值待核对。"),
            "primary_link": primary,
            "target": target,
            "candidates": candidates,
            "other_same_number_links": other_same_number,
            "original_target_protected": protected,
            "warning": (
                "检测到另一单位的同号航次关联，仅并列展示，未改指火情原引用目标。"
                if other_same_number else ""
            ),
        }

    # ------------------------------------------------------------ 迁移执行
    def _fingerprint(self, sources: list[dict[str, Any]]) -> str:
        payload = json_dumps([(s.get("source_id"), s.get("rev", 1)) for s in sources])
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]

    def _next_id(self, doc: dict[str, Any], seq_key: str, prefix: str, width: int = 4) -> str:
        doc.setdefault("seq", {})
        doc["seq"][seq_key] = int(doc["seq"].get(seq_key, 0)) + 1
        return f"{prefix}-{doc['seq'][seq_key]:0{width}d}"

    def _audit(self, doc: dict[str, Any], action: str, actor: str, detail: str) -> None:
        doc.setdefault("audit", []).append(
            {"at": now_iso(), "action": action, "actor": actor or "系统", "detail": detail}
        )

    def scan(self, actor: str = "迁移管理员", remark: str | None = None) -> dict[str, Any]:
        with store.edit(self.MODULE) as doc:
            scan = self._do_scan(doc, actor, remark)
            return {"ok": True, "message": f"迁移扫描完成：{scan['source_count']} 条旧关系，"
                    f"唯一可确认 {scan['confirmed_count']} 条，待核对 {scan['pending_count']} 条。",
                    "scan": scan, "preview": doc["pending_apply"]["items"]}

    def _do_scan(self, doc: dict[str, Any], actor: str, remark: str | None) -> dict[str, Any]:
        sources = doc.get("legacy_sources", [])
        items = []
        confirmed = 0
        pending = 0
        for src in sources:
            resolved = self._resolve_source(src)
            if resolved["status"] == CONFIRMED:
                confirmed += 1
            else:
                pending += 1
            items.append({
                "source_id": src["source_id"],
                "旧记录编号": src.get("旧记录编号"),
                "归属单位": src.get("归属单位", ""),
                "航次业务号": src.get("航次业务号", ""),
                "status": resolved["status"],
                "target_id": resolved.get("target_id"),
                "reason": resolved.get("reason", ""),
            })
        doc.setdefault("seq", {})
        doc["seq"]["scan"] = int(doc["seq"].get("scan", 0)) + 1
        scan = {
            "scan_id": f"SCAN-{doc['seq']['scan']:03d}",
            "scanned_at": now_iso(),
            "actor": actor,
            "remark": remark or "",
            "source_count": len(sources),
            "confirmed_count": confirmed,
            "pending_count": pending,
            "fingerprint": self._fingerprint(sources),
        }
        doc["scan"] = scan
        doc["pending_apply"] = {"scan_id": scan["scan_id"], "items": items}
        doc["stage"] = "scanned"
        self._audit(doc, "migration_scan", actor,
                    f"扫描旧台账 {len(sources)} 条（唯一 {confirmed} / 待核对 {pending}），指纹 {scan['fingerprint']}")
        return scan

    def apply(self, actor: str = "迁移管理员", remark: str | None = None) -> dict[str, Any]:
        with store.edit(self.MODULE) as doc:
            scan = doc.get("scan") or self._do_scan(doc, actor, remark)
            receipt, stats = self._do_apply(doc, scan, actor, remark)
            return {
                "ok": True,
                "message": stats["message"],
                "receipt": receipt,
                "created_links": stats["created_links"],
                "updated_links": stats["updated_links"],
                "idempotent": stats["idempotent"],
            }

    def migrate(self, actor: str = "迁移管理员", remark: str | None = None) -> dict[str, Any]:
        """一次完成扫描+合并+回执；同指纹重复迁移返回同一回执，不造第二条批次/核实。"""
        with store.edit(self.MODULE) as doc:
            scan = self._do_scan(doc, actor, remark)
            receipt, stats = self._do_apply(doc, scan, actor, remark)
            return {
                "ok": True,
                "message": stats["message"],
                "receipt": receipt,
                "scan": scan,
                "created_links": stats["created_links"],
                "updated_links": stats["updated_links"],
                "idempotent": stats["idempotent"],
            }

    def _do_apply(
        self, doc: dict[str, Any], scan: dict[str, Any], actor: str, remark: str | None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        fingerprint = scan["fingerprint"]
        existing_receipt = next(
            (r for r in doc.get("receipts", [])
             if r.get("kind") == "migration" and r.get("fingerprint") == fingerprint),
            None,
        )
        if existing_receipt is not None:
            linked = [l for l in doc["links"] if l.get("receipt_id") == existing_receipt["receipt_id"]]
            doc["stage"] = "applied"
            self._audit(doc, "migration_repeat", actor,
                        f"重复迁移命中同一扫描指纹 {fingerprint}，复用回执 {existing_receipt['receipt_id']}，"
                        f"未新建批次、未覆盖切换补报关联")
            return existing_receipt, {
                "idempotent": True,
                "message": f"迁移回执 {existing_receipt['receipt_id']}（批次 {existing_receipt['batch_no']}）已存在，"
                           "重复迁移幂等返回，未重复建立关联或核实。",
                "created_links": 0,
                "updated_links": 0,
                "confirmed_link_ids": [l["link_id"] for l in linked if l["status"] == CONFIRMED],
            }

        sources = {s["source_id"]: s for s in doc.get("legacy_sources", [])}
        preview = {item["source_id"]: item for item in (doc.get("pending_apply") or {}).get("items", [])}

        receipt_id = self._next_id(doc, "receipt", "MIG-RCPT", width=4)
        batch_no = f"PC-MIG-{int(doc['seq']['receipt']):04d}"
        created_links: list[str] = []
        updated_links: list[str] = []
        confirmed_ids: list[str] = []
        pending_ids: list[str] = []

        for source in doc.get("legacy_sources", []):
            sid = source["source_id"]
            resolved = self._resolve_source(source)
            old = next((l for l in doc["links"] if l.get("source_id") == sid), None)
            if old is not None:
                # 仅刷新机器映射快照；人工补证内容与确认状态不降级、不覆盖。
                old["航次业务号"] = source.get("航次业务号", "") or old.get("航次业务号", "")
                old["归属单位"] = source.get("归属单位", "") or old.get("归属单位", "")
                old["target_module"] = "aerial_patrol" if resolved.get("target_id") else old.get("target_module")
                old["target_id"] = resolved.get("target_id") or old.get("target_id")
                if resolved["status"] == CONFIRMED and old.get("status") != CONFIRMED:
                    old["status"] = CONFIRMED
                    old["核对原因"] = ""
                    old["receipt_id"] = receipt_id
                    old["确认批次"] = batch_no
                    old["confirmed_at"] = now_iso()
                    old["confirmed_by"] = "迁移回执"
                    confirmed_ids.append(old["link_id"])
                elif resolved["status"] == TO_CHECK and old.get("status") != CONFIRMED:
                    old["status"] = TO_CHECK
                    old["核对原因"] = resolved["reason"]
                    pending_ids.append(old["link_id"])
                old["updated_at"] = now_iso()
                updated_links.append(old["link_id"])
                continue

            link_id = self._next_id(doc, "link", "ML", width=3)
            is_confirmed = resolved["status"] == CONFIRMED
            target = resolved.get("target") or (
                store.find("aerial_patrol", int(resolved["target_id"])) if resolved.get("target_id") else None
            )
            evidence = [{
                "evidence_id": f"EV-SCAN-{sid}",
                "type": "存量台账扫描",
                "content": (
                    f"旧台账 {source.get('旧记录编号')}（单位：{source.get('归属单位') or '空缺'}，"
                    f"业务号：{source.get('航次业务号') or '空缺'}）与新系统航次比对"
                    + (f"，命中 {target.get('任务编号')}" if target else "，未唯一命中")
                ),
                "provided_by": actor,
                "at": now_iso(),
            }]
            if is_confirmed and target is not None:
                evidence.append({
                    "evidence_id": f"EV-COORD-{sid}",
                    "type": "单位与点位核对",
                    "content": (
                        f"归属单位一致（{source.get('归属单位')}），历史点位「{source.get('历史点位') or '—'}」"
                        f"与任务 {target.get('任务编号')}「{target.get('巡护区域')}」一致，"
                        f"关联火情 FR-{int(source.get('fire_report_id', 0)):03d}"
                        if source.get("fire_report_id") else
                        f"归属单位一致（{source.get('归属单位')}），航线/区域匹配任务 {target.get('任务编号')}"
                    ),
                    "provided_by": "迁移核对",
                    "at": now_iso(),
                })
            link = {
                "link_id": link_id,
                "source_id": sid,
                "来源": "存量迁移",
                "旧记录编号": source.get("旧记录编号"),
                "旧序号": source.get("旧序号"),
                "归属单位": source.get("归属单位", ""),
                "航次业务号": source.get("航次业务号", ""),
                "机组": source.get("机组", ""),
                "飞行员": source.get("飞行员", ""),
                "飞行日期": source.get("飞行日期", ""),
                "巡护区域": source.get("巡护区域", ""),
                "飞行路线": source.get("飞行路线", ""),
                "历史点位": source.get("历史点位", ""),
                "target_module": "aerial_patrol" if is_confirmed else None,
                "target_id": resolved.get("target_id"),
                "target_任务编号": target.get("任务编号") if target else "",
                "target_unit": target.get("归属单位", "") if target else "",
                "fire_report_id": source.get("fire_report_id"),
                "status": CONFIRMED if is_confirmed else TO_CHECK,
                "核对原因": resolved["reason"],
                "确认批次": batch_no if is_confirmed else "",
                "receipt_id": receipt_id if is_confirmed else "",
                "证据": evidence,
                "revision": 1,
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "confirmed_at": now_iso() if is_confirmed else None,
                "confirmed_by": "迁移回执" if is_confirmed else None,
            }
            doc["links"].append(link)
            created_links.append(link_id)
            if is_confirmed:
                confirmed_ids.append(link_id)
            else:
                pending_ids.append(link_id)

        receipt = {
            "receipt_id": receipt_id,
            "batch_no": batch_no,
            "kind": "migration",
            "issued_at": now_iso(),
            "actor": actor,
            "remark": remark or "",
            "scan_id": scan.get("scan_id"),
            "fingerprint": fingerprint,
            "source_count": len(sources),
            "confirmed_count": len(confirmed_ids),
            "pending_count": len(pending_ids),
            "link_ids": confirmed_ids,
            "pending_link_ids": pending_ids,
            "message": (
                f"航次迁移回执 {receipt_id}（确认批次 {batch_no}）："
                f"确认 {len(confirmed_ids)} 条存量关联，待核对 {len(pending_ids)} 条；"
                "待核对旧号保留原值与原因，不生成派核凭条。"
            ),
        }
        doc["receipts"].append(receipt)
        doc["stage"] = "applied"
        doc["last_receipt_id"] = receipt_id
        self._audit(doc, "migration_apply", actor,
                    receipt["message"] + f" 新建关联 {created_links}，更新 {updated_links}。")
        return receipt, {
            "idempotent": False,
            "message": receipt["message"],
            "created_links": created_links,
            "updated_links": updated_links,
            "confirmed_link_ids": confirmed_ids,
            "pending_link_ids": pending_ids,
        }

    # ------------------------------------------------------------ 切换补报/补证
    def set_switch(self, open_flag: bool, actor: str = "值守席", remark: str | None = None) -> dict[str, Any]:
        with store.edit(self.MODULE) as doc:
            doc["switch_open"] = bool(open_flag)
            self._audit(doc, "switch_window", actor,
                        f"迁移切换窗口{'开启' if open_flag else '关闭'}。{remark or ''}")
            return {"ok": True, "switch_open": bool(open_flag),
                    "message": f"迁移切换窗口已{'开启' if open_flag else '关闭'}；窗口内补报关联按切换补报留存，迁移合并不覆盖。"}

    def add_association(self, body: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
        old_ref = str(_pick(body, "旧记录编号", "old_ref", "old_record_no", default="") or "").strip()
        if not old_ref:
            return {"ok": False, "reason_code": "MISSING_OLD_REF",
                    "message": "补报航空关联必须提供旧记录编号（如“航空巡护3号”）。"}
        unit = str(_pick(body, "归属单位", "单位", "unit", default="") or "").strip()
        voyage_no = str(_pick(body, "航次业务号", "业务号", "voyage_no", "任务编号", default="") or "").strip()
        target_id = _pick(body, "aerial_patrol_id", "target_id", "航次记录id", default=None)
        actor_name = actor or str(_pick(body, "actor", "记录人", "补报人", default="切换补报") or "切换补报")
        remark = str(_pick(body, "remark", "备注", "说明", default="") or "")

        with store.edit(self.MODULE) as doc:
            parsed = parse_old_ref(old_ref)
            canonical = parsed["canonical"] or old_ref

            # 自然键去重：同旧号+同单位+同业务号的补报不重复建关联。
            for link in doc["links"]:
                if (
                    link.get("旧记录编号") == canonical
                    and link.get("归属单位", "") == unit
                    and link.get("航次业务号", "") == voyage_no
                ):
                    return {"ok": True, "duplicate": True, "link": link,
                            "message": f"同号同单位同业务号的补报关联 {link['link_id']} 已存在，未重复登记。"}

            target = None
            if target_id not in (None, ""):
                target = store.find("aerial_patrol", int(target_id))
                if target is None:
                    return {"ok": False, "reason_code": "TARGET_NOT_FOUND",
                            "message": f"补报关联指向的航空巡护任务 #{target_id} 不存在。"}
            elif voyage_no:
                target = next(
                    (r for r in store.rows("aerial_patrol")
                     if str(r.get("任务编号", "")).strip().casefold() == voyage_no.casefold()),
                    None,
                )

            link_id = self._next_id(doc, "link", "ML", width=3)
            link = {
                "link_id": link_id,
                "source_id": None,  # 切换窗口新补交，不属于扫描源，迁移 apply 永不覆盖
                "来源": "切换补报",
                "旧记录编号": canonical,
                "旧序号": parsed["seq"],
                "归属单位": unit,
                "航次业务号": voyage_no or (target.get("任务编号") if target else ""),
                "机组": str(_pick(body, "机组", "crew", default="") or ""),
                "飞行员": str(_pick(body, "飞行员", "pilot", default="") or ""),
                "飞行日期": str(_pick(body, "飞行日期", "flight_date", default="") or ""),
                "巡护区域": str(_pick(body, "巡护区域", "area", default="") or ""),
                "飞行路线": str(_pick(body, "飞行路线", "route", default="") or ""),
                "历史点位": str(_pick(body, "历史点位", "点位", "point", default="") or ""),
                "target_module": "aerial_patrol" if target else None,
                "target_id": int(target["id"]) if target else None,
                "target_任务编号": target.get("任务编号") if target else (voyage_no or ""),
                "target_unit": target.get("归属单位", "") if target else unit,
                "fire_report_id": _pick(body, "fire_report_id", default=None),
                # 迁移尚未给新关系发确认：即使能匹配到任务，也保持待确认，须补证后确认。
                "status": PENDING_CONFIRM,
                "核对原因": (
                    "切换窗口补报的同号关联，迁移尚未发确认；补证并确认后方可作为派核依据。"
                    if (unit and (voyage_no or target))
                    else "补报信息不完整：需补归属单位与航次业务号/目标任务后才能定位，旧号原值保留。"
                ),
                "确认批次": "",
                "receipt_id": "",
                "证据": [{
                    "evidence_id": f"EV-ADD-{link_id}",
                    "type": "切换补报",
                    "content": remark or f"迁移切换窗口由{unit or '未知单位'}补报同号航次关联（旧号 {canonical}）",
                    "provided_by": actor_name,
                    "at": now_iso(),
                }],
                "revision": 1,
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "confirmed_at": None,
                "confirmed_by": None,
                "switch_window": bool(doc.get("switch_open")),
            }
            doc["links"].append(link)
            self._audit(doc, "association_added", actor_name,
                        f"切换补报关联 {link_id}：{canonical} / {unit or '单位缺失'} / {link['航次业务号']} → "
                        f"aerial_patrol#{link['target_id']}，状态待确认")
            return {"ok": True, "message": f"已登记切换补报关联 {link_id}（{canonical}·{unit or '单位缺失'}），"
                    "迁移未发确认前为待确认，可继续补证。", "link": link}

    def add_evidence(self, link_id: str, body: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
        with store.edit(self.MODULE) as doc:
            link = next((l for l in doc["links"] if l.get("link_id") == link_id), None)
            if link is None:
                return {"ok": False, "reason_code": "LINK_NOT_FOUND", "message": f"迁移关联 {link_id} 不存在。"}
            actor_name = actor or str(_pick(body, "actor", "提供人", default="补证人员") or "补证人员")
            etype = str(_pick(body, "evidence_type", "类型", default="补证材料") or "补证材料")
            content = str(_pick(body, "content", "内容", "说明", "材料", default="") or "").strip()
            if not content:
                return {"ok": False, "reason_code": "EMPTY_EVIDENCE", "message": "补证内容不能为空。"}

            fields = body.get("fields") if isinstance(body.get("fields"), dict) else {}
            for cn_key, field_key in [
                ("归属单位", "归属单位"), ("单位", "归属单位"),
                ("航次业务号", "航次业务号"), ("业务号", "航次业务号"),
                ("机组", "机组"), ("飞行员", "飞行员"),
                ("飞行日期", "飞行日期"), ("巡护区域", "巡护区域"),
                ("飞行路线", "飞行路线"), ("历史点位", "历史点位"), ("点位", "历史点位"),
            ]:
                if cn_key in fields and str(fields[cn_key] or "").strip():
                    link[field_key] = str(fields[cn_key]).strip()
            # 顶层字段也允许直接补
            for key in ("归属单位", "航次业务号", "机组", "飞行员", "飞行日期", "巡护区域", "飞行路线", "历史点位"):
                if key in body and str(body[key] or "").strip():
                    link[key] = str(body[key]).strip()

            doc.setdefault("seq", {})
            doc["seq"]["evidence"] = int(doc["seq"].get("evidence", 0)) + 1
            evidence = {
                "evidence_id": f"EV-{doc['seq']['evidence']:04d}",
                "type": etype,
                "content": content,
                "provided_by": str(_pick(body, "provider", "提供人", default=actor_name) or actor_name),
                "at": now_iso(),
            }
            link.setdefault("证据", []).append(evidence)

            # 补证后尝试重新匹配目标快照（不自动确认，确认需显式动作）。
            if link.get("航次业务号"):
                target = next(
                    (r for r in store.rows("aerial_patrol")
                     if str(r.get("任务编号", "")).strip().casefold() == str(link["航次业务号"]).casefold()),
                    None,
                )
                if target is not None:
                    link["target_module"] = "aerial_patrol"
                    link["target_id"] = int(target["id"])
                    link["target_任务编号"] = target.get("任务编号")
                    link["target_unit"] = target.get("归属单位", "")
            link["核对原因"] = self._pending_reason(link)
            link["updated_at"] = now_iso()
            self._audit(doc, "link_evidence", actor_name,
                        f"关联 {link_id} 补证「{etype}」：{content[:60]}")
            reason_hint = f" 当前核对原因：{link['核对原因']}" if link["核对原因"] else " 要素已齐，可执行确认。"
            return {"ok": True, "message": f"已为 {link_id} 追加补证材料（共 {len(link['证据'])} 条）。{reason_hint}",
                    "link": link}

    @staticmethod
    def _missing_identity(link: dict[str, Any]) -> list[str]:
        missing = []
        if not str(link.get("旧记录编号") or "").strip():
            missing.append("旧记录编号")
        if not str(link.get("归属单位") or "").strip():
            missing.append("归属单位")
        if not str(link.get("航次业务号") or "").strip() and not link.get("target_id"):
            missing.append("航次业务号/目标航次")
        return missing

    def _pending_reason(self, link: dict[str, Any]) -> str:
        """为仍未确认的关联生成持久化的“需核对原因”；已确认则清空。"""
        if link.get("status") == CONFIRMED:
            return ""
        missing = self._missing_identity(link)
        if missing:
            return "身份要素不全，缺少：" + "、".join(missing) + "；旧号原值保留，补证后核对，不猜测映射。"
        biz = str(link.get("航次业务号") or "").strip()
        target = None
        if link.get("target_id"):
            target = store.find("aerial_patrol", int(link["target_id"]))
        if target is None and biz:
            matches = [
                r for r in store.rows("aerial_patrol")
                if str(r.get("任务编号", "")).strip().casefold() == biz.casefold()
            ]
            if len(matches) == 1:
                target = matches[0]
            elif len(matches) > 1:
                return f"航次业务号「{biz}」匹配到多个航次，需核对归属单位、日期与点位。"
            else:
                return (f"补证业务号「{biz}」在航空巡护台账中无对应航次，需补真实任务记录或飞行计划凭证后核对；"
                        "旧号原值保留，不能据此生成凭条。")
        if target is None:
            return "缺少可定位的航次业务号或目标任务，需补归属单位、业务号、飞行日期/点位等凭证。"
        target_unit = str(target.get("归属单位") or "").strip()
        link_unit = str(link.get("归属单位") or "").strip()
        if target_unit and link_unit and target_unit != link_unit:
            return f"归属单位「{link_unit}」与目标任务登记单位「{target_unit}」不一致，需补证核对。"
        return "要素已齐，待补证确认；确认后方可作为派核依据。"

    def confirm_link(self, link_id: str, body: dict[str, Any] | None = None, actor: str | None = None) -> dict[str, Any]:
        body = body or {}
        with store.edit(self.MODULE) as doc:
            link = next((l for l in doc["links"] if l.get("link_id") == link_id), None)
            if link is None:
                return {"ok": False, "reason_code": "LINK_NOT_FOUND", "message": f"迁移关联 {link_id} 不存在。"}
            actor_name = actor or str(_pick(body, "actor", "确认人", default="迁移值班员") or "迁移值班员")

            missing = self._missing_identity(link)
            if missing:
                link["核对原因"] = self._pending_reason(link)
                link["updated_at"] = now_iso()
                return {"ok": False, "reason_code": "IDENTITY_INCOMPLETE",
                        "message": f"关联 {link_id} 缺少 {('、'.join(missing))}，不能确认；请先补证。",
                        "missing": missing, "link": link}
            if not link.get("证据"):
                link["核对原因"] = "尚无补证材料；同号链接须先补单位/业务号/凭证再确认。"
                return {"ok": False, "reason_code": "EVIDENCE_REQUIRED",
                        "message": f"关联 {link_id} 尚无补证材料，同号链接须先补证再确认。", "link": link}

            # 目标唯一性复核：业务号/目标必须在当前航空台账中唯一存在且单位不冲突。
            target = None
            if link.get("target_id"):
                target = store.find("aerial_patrol", int(link["target_id"]))
            if target is None and link.get("航次业务号"):
                matches = [r for r in store.rows("aerial_patrol")
                           if str(r.get("任务编号", "")).strip().casefold() == str(link["航次业务号"]).casefold()]
                if len(matches) == 1:
                    target = matches[0]
                    link["target_id"] = int(target["id"])
                    link["target_module"] = "aerial_patrol"
            if target is None:
                link["核对原因"] = self._pending_reason(link)
                link["updated_at"] = now_iso()
                return {"ok": False, "reason_code": "TARGET_UNRESOLVED",
                        "message": f"关联 {link_id} 的航次业务号在航空巡护台账中无唯一目标，不能确认。", "link": link}
            target_unit = str(target.get("归属单位") or "").strip()
            link_unit = str(link.get("归属单位") or "").strip()
            if target_unit and link_unit and target_unit != link_unit:
                link["核对原因"] = self._pending_reason(link)
                link["updated_at"] = now_iso()
                return {"ok": False, "reason_code": "UNIT_CONFLICT",
                        "message": f"归属单位「{link_unit}」与目标任务登记单位「{target_unit}」不一致，需继续核对。",
                        "link": link}

            if link.get("status") != CONFIRMED:
                doc.setdefault("seq", {})
                doc["seq"]["batch_supp"] = int(doc["seq"].get("batch_supp", 0)) + 1
                link["status"] = CONFIRMED
                link["确认批次"] = f"PC-SUPP-{doc['seq']['batch_supp']:04d}"
                link["confirmed_at"] = now_iso()
                link["confirmed_by"] = actor_name
                link["核对原因"] = ""
                link["updated_at"] = now_iso()
                self._audit(doc, "link_confirmed", actor_name,
                            f"补证确认关联 {link_id}：{link.get('旧记录编号')}·{link.get('归属单位')}·"
                            f"{link.get('航次业务号')} → aerial_patrol#{link['target_id']}，批次 {link['确认批次']}")
            return {"ok": True, "message": f"关联 {link_id} 已补证确认（批次 {link['确认批次']}），"
                    f"可作为该单位同号航次的确定依据。", "link": link}

    # ------------------------------------------------------------ 接报档案
    def append_reception(self, fire_report_id: int, body: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
        with store.edit(self.MODULE) as doc:
            fire = store.find("fire_report", int(fire_report_id))
            if fire is None:
                return {"ok": False, "reason_code": "FIRE_NOT_FOUND",
                        "message": f"火情档案 {fire_report_id} 不存在，补记无法回填。"}
            content = str(_pick(body, "内容", "content", "备注", "说明", default="") or "").strip()
            if not content:
                return {"ok": False, "reason_code": "EMPTY_NOTE", "message": "补记内容不能为空。"}
            actor_name = actor or str(_pick(body, "记录人", "记录人", "recorder", default="值守席") or "值守席")
            doc.setdefault("seq", {})
            doc["seq"]["reception"] = int(doc["seq"].get("reception", 1)) + 1
            rec = {
                "rec_id": f"RCV-{doc['seq']['reception']:04d}",
                "fire_report_id": int(fire_report_id),
                "fire_code": f"FR-{int(fire_report_id):03d}",
                "kind": str(_pick(body, "类型", "kind", default="接报补记") or "接报补记"),
                "记录时间": now_iso(),
                "记录人": actor_name,
                "内容": content,
                "可查": True,
                "related": body.get("related") if isinstance(body.get("related"), dict) else {},
            }
            doc["receptions"].append(rec)
            self._audit(doc, "reception_note", actor_name, f"火情 FR-{int(fire_report_id):03d} 回填补记 {rec['rec_id']}")
            return {"ok": True, "message": f"补记 {rec['rec_id']} 已回填到 FR-{int(fire_report_id):03d} 原接报档案，可随时查询。",
                    "reception": rec}

    def original_receiver(self, doc: dict[str, Any], fire_id: int) -> dict[str, Any] | None:
        entries = [r for r in doc.get("receptions", []) if r.get("fire_report_id") == fire_id]
        originals = [r for r in entries if r.get("kind") == "原始接报"]
        return (originals or entries or [None])[0]

    # ------------------------------------------------------------ 火情发起核实
    def initiate_verification(self, fire_report_id: int, body: dict[str, Any] | None = None,
                               actor: str | None = None) -> dict[str, Any]:
        body = body or {}
        try:
            fire_id = int(fire_report_id)
        except (TypeError, ValueError):
            return {"ok": False, "reason_code": "BAD_FIRE_ID", "message": f"火情编号无效：{fire_report_id}"}

        with store.edit(self.MODULE) as doc:
            fire = store.find("fire_report", fire_id)
            if fire is None:
                return {"ok": False, "reason_code": "FIRE_NOT_FOUND",
                        "message": f"火情档案 {fire_id} 不存在，无法发起航空线索核实。"}

            original = self.original_receiver(doc, fire_id)
            original_receiver = str((original or {}).get("接报员") or (original or {}).get("记录人") or "值守席")
            actor_name = actor or str(_pick(body, "actor", "发起人", "operator", default="") or "").strip() or original_receiver
            role = str(_pick(body, "actor_role", "角色", "role", default="") or "").strip()
            operator_qualified = (
                actor_name == original_receiver
                or role in DUTY_ROLES
                or not str(_pick(body, "actor", "发起人", default="") or "").strip()
            )
            operator_info = {
                "actor": actor_name,
                "actor_role": role or ("原接报员" if actor_name == original_receiver else ""),
                "original_receiver": original_receiver,
                "original_reception_id": (original or {}).get("rec_id"),
                "is_original_receiver": actor_name == original_receiver,
                "qualified": bool(operator_qualified),
                "basis": (
                    f"原接报档案 {(original or {}).get('rec_id', '')} 记载当班接报员为 {original_receiver}；"
                    "凭已确认的历史航空关联办理派核"
                    if actor_name == original_receiver else
                    ("值班/指挥岗位资格" if role in DUTY_ROLES else "未匹配原接报人或值班岗位")
                ),
            }
            if not operator_qualified:
                return {
                    "ok": False, "reason_code": "OPERATOR_NOT_QUALIFIED",
                    "message": f"「{actor_name}」不具备从新界面接手派核的资格：派核须由火情原接报员（{original_receiver}）"
                               "或接报员/值守席/值班长/指挥长岗位办理；旧链接可继续查证，但不能据此交派核实。",
                    "operator": operator_info,
                }

            cross_refs = fire.get("_cross_refs", {}) or {}
            anchor_ref_ids = [int(x) for x in cross_refs.get("aerial_patrol", []) if isinstance(x, int) or str(x).isdigit()]
            explicit_link_id = str(_pick(body, "link_id", "关联id", default="") or "").strip()
            explicit_old_ref = str(_pick(body, "old_ref", "旧记录编号", default="") or "").strip()

            link = None
            if explicit_link_id:
                link = next((l for l in doc["links"] if l.get("link_id") == explicit_link_id), None)
                if link is None:
                    return {"ok": False, "reason_code": "LINK_NOT_FOUND",
                            "message": f"指定的航次迁移关联 {explicit_link_id} 不存在。", "operator": operator_info}
            else:
                candidates = [
                    l for l in doc["links"]
                    if l.get("status") == CONFIRMED
                    and (
                        (l.get("target_module") == "aerial_patrol" and l.get("target_id") in anchor_ref_ids)
                        or l.get("fire_report_id") == fire_id
                    )
                ]
                candidates.sort(key=lambda l: (not l.get("receipt_id"), l.get("link_id", "")))
                if candidates:
                    link = candidates[0]
                else:
                    anchored_all = [
                        l for l in doc["links"]
                        if (l.get("target_module") == "aerial_patrol" and l.get("target_id") in anchor_ref_ids)
                        or l.get("fire_report_id") == fire_id
                    ]
                    if anchored_all:
                        bad = anchored_all[0]
                        return {
                            "ok": False, "reason_code": "VOYAGE_NOT_CONFIRMED",
                            "message": f"本火情原航空引用「{bad.get('旧记录编号')}」的迁移关联状态为「{bad.get('status')}」："
                                       f"{bad.get('核对原因') or '迁移尚未确认'}。该同号/待定位链接可补证，"
                                       "但不能向地面组发出无法判明航次的凭条。",
                            "operator": operator_info, "link": bad,
                        }
                    return {
                        "ok": False, "reason_code": "MIGRATION_REQUIRED",
                        "message": "尚未找到本火情航空来源的迁移回执关联，请先执行航次迁移并确认「航空巡护3号」映射。",
                        "operator": operator_info, "anchor_aerial_patrol_ids": anchor_ref_ids,
                    }

            # 身份闸门：必须已确认。
            if link.get("status") != CONFIRMED:
                return {
                    "ok": False, "reason_code": "VOYAGE_NOT_CONFIRMED",
                    "message": f"关联 {link['link_id']} 尚未确认（当前「{link.get('status')}」）："
                               f"{link.get('核对原因') or '需补证核对'}。不能生成无法判明航次的派核凭条。",
                    "operator": operator_info, "link": link,
                }

            # 显式指定关联时，仍须锚定本火情看板的原始航空来源；
            # 另一单位的同号航次即使已补证确认，也不能替代原引用发起核实。
            if explicit_link_id:
                anchored_here = (
                    (link.get("target_module") == "aerial_patrol" and link.get("target_id") in anchor_ref_ids)
                    or link.get("fire_report_id") == fire_id
                )
                if not anchored_here:
                    return {
                        "ok": False, "reason_code": "LINK_NOT_ANCHORED",
                        "message": f"关联 {link['link_id']}（{link.get('旧记录编号')}·{link.get('归属单位','单位缺失')}）"
                                   "不属于本火情看板的原始航空来源；历史引用不能改指另一单位的同号航次，"
                                   "请用火情2号原“航空巡护3号”的迁移回执关联发起核实。",
                        "operator": operator_info, "link": link,
                    }

            # 回执闸门：迁移确认的关联必须能定位到迁移回执与确认批次。
            receipt = None
            if link.get("receipt_id"):
                receipt = next((r for r in doc["receipts"] if r.get("receipt_id") == link["receipt_id"]), None)
                if receipt is None:
                    return {"ok": False, "reason_code": "RECEIPT_MISSING",
                            "message": f"关联 {link['link_id']} 引用的迁移回执 {link['receipt_id']} 不存在，不能凭旧号猜测派核。",
                            "operator": operator_info, "link": link}
            elif link.get("确认批次", "").startswith("PC-SUPP"):
                receipt = {
                    "receipt_id": "",
                    "batch_no": link.get("确认批次"),
                    "kind": "supplement_confirmation",
                    "issued_at": link.get("confirmed_at"),
                }
            else:
                return {"ok": False, "reason_code": "RECEIPT_MISSING",
                        "message": f"关联 {link['link_id']} 缺少迁移回执/补证批次，无法作为可核实依据。",
                        "operator": operator_info, "link": link}

            target = store.find("aerial_patrol", int(link["target_id"])) if link.get("target_id") else None
            if target is None:
                return {"ok": False, "reason_code": "TARGET_MISSING",
                        "message": f"关联指向的存量航次记录 aerial_patrol#{link.get('target_id')} 已不存在。",
                        "operator": operator_info, "link": link}

            # 幂等：同一火情 + 同一迁移关联只允许一条有效核实请求。
            dedup_key = f"fire:{fire_id}:link:{link['link_id']}"
            existing = next(
                (v for v in doc["verifications"]
                 if v.get("dedup_key") == dedup_key and v.get("status") not in ("已作废", "已撤回")),
                None,
            )
            if existing is not None:
                self._audit(doc, "aviation_verify_repeat", actor_name,
                            f"重复发起命中去重键 {dedup_key}，返回凭条 {existing['request_id']}，未造第二条核实")
                return {
                    "ok": True, "duplicate": True,
                    "message": f"该火情对同一航次关联的核实请求已发起（凭条 {existing['request_id']}），"
                               "重复请求未生成第二条核实。",
                    "verification": existing, "link": link, "receipt": receipt,
                    "operator": operator_info,
                }

            doc.setdefault("seq", {})
            doc["seq"]["verification"] = int(doc["seq"].get("verification", 0)) + 1
            request_id = f"AVV-{doc['seq']['verification']:04d}"
            old_ref_display = link.get("旧记录编号") or explicit_old_ref or f"航空巡护{link.get('旧序号')}号"
            slip = {
                "request_id": request_id,
                "凭条编号": f"PAIH-{doc['seq']['verification']:04d}",
                "类型": "航空线索核实派核凭条",
                "status": "已发起",
                "fire_report_id": fire_id,
                "fire_code": f"FR-{fire_id:03d}",
                "fire_location": fire.get("火点位置", ""),
                "old_ref": old_ref_display,
                "link_id": link["link_id"],
                "receipt_id": receipt.get("receipt_id", ""),
                "batch_no": receipt.get("batch_no", ""),
                "voyage_no": link.get("航次业务号") or target.get("任务编号"),
                "unit": link.get("归属单位") or target.get("归属单位", ""),
                "aerial_patrol_id": int(target["id"]),
                "aerial_task_no": target.get("任务编号"),
                "pilot": link.get("飞行员") or target.get("飞行员", ""),
                "flight_date": link.get("飞行日期") or target.get("飞行日期", ""),
                "route": link.get("飞行路线") or target.get("飞行路线", ""),
                "history_point": link.get("历史点位") or "",
                "operator": operator_info["actor"],
                "operator_role": operator_info["actor_role"],
                "operator_is_original_receiver": operator_info["is_original_receiver"],
                "qualification_basis": operator_info["basis"],
                "ground_team": "",
                "created_at": now_iso(),
                "dedup_key": dedup_key,
                "reception_note_id": None,
            }
            doc["verifications"].append(slip)

            # 补记回填原接报档案（与凭条同一事务，保证可查）。
            doc["seq"]["reception"] = int(doc["seq"].get("reception", 1)) + 1
            rec_id = f"RCV-{doc['seq']['reception']:04d}"
            note = {
                "rec_id": rec_id,
                "fire_report_id": fire_id,
                "fire_code": f"FR-{fire_id:03d}",
                "kind": "核实发起补记",
                "记录时间": now_iso(),
                "记录人": actor_name,
                "内容": (
                    f"接报员 {actor_name} 凭航次迁移回执 {receipt.get('receipt_id') or receipt.get('batch_no')}"
                    f"（确认批次 {receipt.get('batch_no')}）定位存量航次关联 {link['link_id']}："
                    f"{old_ref_display}＝{slip['voyage_no']}（{slip['unit']}，航空巡护任务#{target['id']}，"
                    f"点位 {slip['history_point'] or fire.get('火点位置','')}）。"
                    f"已从火情 FR-{fire_id:03d} 发起航空线索核实，派核凭条 {request_id} 生成，"
                    "航次身份可判明，可交地面组核实。"
                ),
                "可查": True,
                "related": {
                    "verify_id": request_id,
                    "receipt_id": receipt.get("receipt_id", ""),
                    "batch_no": receipt.get("batch_no", ""),
                    "link_id": link["link_id"],
                    "aerial_patrol_id": int(target["id"]),
                },
            }
            doc["receptions"].append(note)
            slip["reception_note_id"] = rec_id
            self._audit(doc, "aviation_verify_created", actor_name,
                        f"火情 FR-{fire_id:03d} 经回执 {receipt.get('receipt_id') or receipt.get('batch_no')} "
                        f"关联 {link['link_id']} 发起核实 {request_id}，补记 {rec_id} 回填接报档案")
            return {
                "ok": True, "duplicate": False,
                "message": f"已用迁移回执 {receipt.get('receipt_id') or receipt.get('batch_no')} 定位 {old_ref_display}"
                           f"（{slip['voyage_no']}·{slip['unit']}），核实凭条 {request_id} 已生成并回填原接报档案。",
                "verification": slip, "link": link, "receipt": receipt,
                "reception_note": note, "operator": operator_info,
            }

    # ------------------------------------------------------------ 看板聚合
    def dashboard_aviation(self) -> dict[str, Any]:
        """数据链路看板：火情的航空来源原链接 + 迁移定位状态。"""
        doc = self.doc()
        items = []
        for fire in store.rows("fire_report"):
            ref_ids = [int(x) for x in (fire.get("_cross_refs", {}) or {}).get("aerial_patrol", [])]
            if not ref_ids:
                continue
            trace = self.resolve_old_ref(f"航空巡护{ref_ids[0]}号", fire_report_id=fire["id"])
            items.append({
                "fire_report_id": fire["id"],
                "fire_code": f"FR-{int(fire['id']):03d}",
                "fire_status": fire.get("status"),
                "fire_location": fire.get("火点位置", ""),
                "aerial_ref_ids": ref_ids,
                "old_ref": f"航空巡护{ref_ids[0]}号",
                "resolved": trace.get("resolved"),
                "resolution": trace.get("resolution"),
                "reason": trace.get("reason"),
                "primary_link": trace.get("primary_link"),
                "target": trace.get("target"),
                "other_same_number": trace.get("other_same_number_links", []),
                "original_target_protected": trace.get("original_target_protected"),
                "latest_receipt": (doc.get("receipts") or [None])[-1],
            })
        state = self.state()
        return {"items": items, "state": {k: state[k] for k in (
            "stage", "switch_open", "latest_receipt", "receipt_count", "link_counts",
            "links_total", "verification_count")}}


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, sort_keys=True)


voyage_service = VoyageMigrationService()
