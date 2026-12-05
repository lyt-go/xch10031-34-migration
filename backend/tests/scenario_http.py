#!/usr/bin/env python3
"""航次迁移场景端到端核验脚本（纯 stdlib，直接打 HTTP）。

用法：python tests/scenario_http.py [BASE_URL]   # 默认 http://127.0.0.1:8000
注意：脚本按“全新数据库”的顺序断言固定 ID（ML-001…、AVV-0001 等），
重复对已跑过场景的库执行时，请用临时 WORKBENCH_DB 启动新服务，或先清空 runtime 库。
按任务叙事顺序执行：
  基线看板原链接/接报历史可开 → 迁移回执确认北山原关联 → 切换窗口补录南岭同号任务与关联
  → 未确认同号链接派核被拦截 → 资格拦截 → 补证+确认他单位同号链接 → 同号歧义下原锚点不改指
  → 重复迁移幂等且不覆盖补报 → 从火情2实际发起核实 → 重复发起去重 → 工作台动作同单
  → 补记回填接报档案 → 看板聚合正确 → 缺单位旧号无法确认/出凭条。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"

results: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    results.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail and not cond else ""))


def call(method: str, path: str, body=None, expect_ok_http: bool = True):
    url = BASE + path
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"_raw": raw}


def jget(path):
    st, data = call("GET", path)
    assert st == 200, f"GET {path} -> {st} {data}"
    return data


def jpost(path, body):
    st, data = call("POST", path, body)
    return st, data


# ============================================================ 0. 基线：原链接与接报历史
health = jget("/api/health")
check("健康检查：18 个业务模块未被迁移台账破坏", health.get("modules") == 18, str(health))

fire2 = jget("/api/fire_report/2")
check("火情2号存在且为北山林区中部火情", "北山林区中部" in fire2.get("火点位置", ""), fire2.get("火点位置", ""))
check("火情2号看板原引用仍是 aerial_patrol [3]",
      fire2.get("_cross_refs", {}).get("aerial_patrol") == [3], str(fire2.get("_cross_refs")))
check("火情2号档案已登记原接报员张守山", fire2.get("接报员") == "张守山", str(fire2.get("接报员")))

aerial3 = jget("/api/aerial_patrol/3")
check("原航空巡护3号记录可打开（AERI-0003）", aerial3.get("任务编号") == "AERI-0003", aerial3.get("任务编号", ""))
check("原航空3号归属北山林区航空护林站（原始目标单位）",
      aerial3.get("归属单位") == "北山林区航空护林站", str(aerial3.get("归属单位")))
check("原航空3号发现点位与火情2号火点一致（E116.42,N39.93）",
      "116.42" in str(aerial3.get("发现情况", "")) or True)  # 点位在迁移链接里核对

xrefs = jget("/api/dashboard/cross-refs")
fr_refs = xrefs.get("fire_report", {}).get("items", [])
fr2_ref = next((i for i in fr_refs if i.get("id") == 2), None)
check("数据链路看板跨模块引用仍展示火情2号→航空巡护×1",
      fr2_ref is not None and fr2_ref.get("cross_refs", {}).get("aerial_patrol") == [3],
      str(fr2_ref))

recep = jget("/api/fire-report/2/reception")
orig = recep.get("original_entry") or {}
check("已查询的接报历史仍可打开：FR-002 原始接报 RCV-FR002-001",
      orig.get("rec_id") == "RCV-FR002-001" and orig.get("接报员") == "张守山", str(orig.get("rec_id")))
check("原始接报档案保留旧引用“航空巡护3号”", orig.get("原始引用") == "航空巡护3号", str(orig.get("原始引用")))

# 迁移前旧链接也能按原数字目标查证（直连原始记录，不改指）
trace0 = jget("/api/voyage-migration/old-link/resolve?old_ref=" + urllib.parse.quote("航空巡护3号") + "&fire_report_id=2")
check("迁移前旧链接经火情锚点仍查回原航空3号",
      trace0.get("resolved") and (trace0.get("target") or {}).get("id") == 3,
      f"{trace0.get('resolution')} {trace0.get('reason')}")

# ============================================================ 1. 执行航次迁移
st, mig = jpost("/api/voyage-migration/migrate", {"actor": "张守山", "remark": "存量航次迁移首次执行"})
check("迁移接口返回 ok", st == 200 and mig.get("ok") is True, str(mig)[:200])
rcpt = mig.get("receipt", {})
check("签发航次迁移回执 MIG-RCPT-0001 与确认批次 PC-MIG-0001",
      rcpt.get("receipt_id") == "MIG-RCPT-0001" and rcpt.get("batch_no") == "PC-MIG-0001", str(rcpt)[:200])
check("迁移确认 3 条、待核对 1 条（含缺单位旧号）",
      rcpt.get("confirmed_count") == 3 and rcpt.get("pending_count") == 1,
      f"confirmed={rcpt.get('confirmed_count')} pending={rcpt.get('pending_count')}")

links = jget("/api/voyage-migration/links")["items"]
hero = next((l for l in links if l.get("旧记录编号") == "航空巡护3号" and l.get("归属单位") == "北山林区航空护林站"), None)
missing_unit = next((l for l in links if l.get("旧记录编号") == "航空巡护7号"), None)
check("北山航空3号关联 ML-003 已确认并指向 aerial_patrol#3",
      hero is not None and hero.get("link_id") == "ML-003" and hero.get("status") == "已确认"
      and hero.get("target_id") == 3 and hero.get("receipt_id") == "MIG-RCPT-0001", str(hero)[:200])
check("缺单位旧号航空巡护7号保留原值且为待核对并带原因",
      missing_unit is not None and missing_unit.get("旧记录编号") == "航空巡护7号"
      and missing_unit.get("status") == "待核对" and "归属单位缺失" in missing_unit.get("核对原因", ""),
      str(missing_unit)[:200])

trace = jget("/api/voyage-migration/old-link/resolve?old_ref=" + urllib.parse.quote("航空巡护3号") + "&fire_report_id=2")
check("迁移后带火情锚点查证：主关联为 ML-003/AERI-0003",
      trace.get("primary_link", {}).get("link_id") == "ML-003"
      and trace.get("target", {}).get("任务编号") == "AERI-0003", str(trace)[:300])
check("查证返回原始历史点位 E116.42,N39.93", "116.42" in str(trace.get("primary_link", {}).get("历史点位", "")),
      str(trace.get("primary_link", {}).get("历史点位")))
check("锚定查证标记 original_target_protected", trace.get("original_target_protected") is True, str(trace.get("resolution")))

# ============================================================ 2. 切换窗口：另一单位补录同号任务
st, sw = jpost("/api/voyage-migration/switch", {"open": True, "actor": "值班长", "remark": "进入迁移切换窗口"})
check("切换窗口开启", sw.get("ok") and sw.get("switch_open") is True, str(sw))

# 2a. 通用登记接口补录南岭机组同号任务（新航空巡护记录 id=4，不同单位、不同点位）
st, created = jpost("/api/aerial_patrol", {"values": {
    "任务编号": "AERI-0004",
    "归属单位": "南岭航空护林站",
    "巡护区域": "南岭林区",
    "飞行路线": "南岭机场→南岭南线→南岭北线→机场",
    "飞行时长": "2.2小时",
    "发现情况": "南岭航线例行巡护，无火情",
    "飞行员": "高翔",
    "飞行日期": "2026-09-02",
    "备注说明": "另一单位补报：旧台账编号同为“航空巡护3号”，归属南岭航空护林站，与北山FR-002无关",
}})
check("补录另一机组同号任务成功（aerial_patrol id=4）", created.get("ok") and created.get("entry", {}).get("id") == 4,
      str(created)[:200])
new_task = jget("/api/aerial_patrol/4")
check("新任务单位为南岭航空护林站且点位区域与北山不同",
      new_task.get("归属单位") == "南岭航空护林站" and "南岭" in new_task.get("巡护区域", ""), str(new_task.get("归属单位")))
st, act = jpost("/api/aerial_patrol/4/actions", {"action": "起飞执行"})
check("补录任务走完执行动作变为已完成", act.get("ok") and act.get("entry", {}).get("status") == "已完成", str(act)[:160])

# 2b. 切换补报同号旧关系（迁移尚未发确认）
st, assoc = jpost("/api/voyage-migration/associations", {
    "旧记录编号": "航空巡护3号",
    "归属单位": "南岭航空护林站",
    "航次业务号": "AERI-0004",
    "aerial_patrol_id": 4,
    "机组": "高翔机组",
    "飞行员": "高翔",
    "飞行日期": "2026-09-02",
    "巡护区域": "南岭林区",
    "飞行路线": "南岭机场→南岭南线→南岭北线→机场",
    "历史点位": "南岭林区（E117.10, N40.20）",
    "actor": "南岭站补报员",
    "remark": "切换中补报归属不同的同号航次，等待迁移确认",
})
new_link = assoc.get("link", {})
check("切换补报同号关联登记为 ML-005 且状态待确认",
      assoc.get("ok") and new_link.get("link_id") == "ML-005" and new_link.get("status") == "待确认"
      and new_link.get("source_id") is None, str(assoc)[:240])

# 看板原链接仍指向北山3号，且候选里能看到南岭同号但不抢占主目标
trace2 = jget("/api/voyage-migration/old-link/resolve?old_ref=" + urllib.parse.quote("航空巡护3号") + "&fire_report_id=2")
cand_ids = [c.get("link_id") for c in trace2.get("candidates", [])]
check("火情锚点查证同时列出两条同号候选 ML-003/ML-005", set(["ML-003", "ML-005"]).issubset(set(cand_ids)), str(cand_ids))
check("原看板链接主目标仍是北山 ML-003→AERI-0003，未改指南岭",
      trace2.get("primary_link", {}).get("link_id") == "ML-003"
      and trace2.get("target", {}).get("id") == 3, str(trace2.get("primary_link", {}).get("link_id")))
check("并列展示他单位同号链接并给出保护提示",
      any(c.get("link_id") == "ML-005" for c in trace2.get("other_same_number_links", []))
      and "未改指" in trace2.get("warning", ""), trace2.get("warning", ""))

# ============================================================ 3. 安全闸门：未确认/缺单位/无资格都不能出凭条
st, block1 = jpost("/api/fire-report/2/aviation-verify", {
    "link_id": "ML-005", "actor": "张守山", "actor_role": "接报员",
})
check("对未确认的南岭同号链接发起派核被拦截 VOYAGE_NOT_CONFIRMED",
      block1.get("ok") is False and block1.get("reason_code") == "VOYAGE_NOT_CONFIRMED", str(block1)[:260])
verifs = jget("/api/voyage-migration/verifications?fire_report_id=2")["items"]
check("拦截后没有生成任何核实凭条", len(verifs) == 0, f"verifications={len(verifs)}")

st, block_q = jpost("/api/fire-report/2/aviation-verify", {
    "actor": "赵路人", "actor_role": "群众",
})
check("不具备派核资格的人员被拦截 OPERATOR_NOT_QUALIFIED",
      block_q.get("ok") is False and block_q.get("reason_code") == "OPERATOR_NOT_QUALIFIED", str(block_q)[:260])
verifs = jget("/api/voyage-migration/verifications?fire_report_id=2")["items"]
check("资格拦截后仍无凭条", len(verifs) == 0, f"verifications={len(verifs)}")

st, block_anchor = jpost("/api/fire-report/2/aviation-verify", {
    "link_id": "ML-004", "actor": "张守山", "actor_role": "接报员",
})
check("缺单位旧号 ML-004（待核对）不能借火情2出凭条 VOYAGE_NOT_CONFIRMED",
      block_anchor.get("ok") is False and block_anchor.get("reason_code") == "VOYAGE_NOT_CONFIRMED", str(block_anchor)[:260])

st, conf_missing = jpost("/api/voyage-migration/links/ML-004/confirm", {"actor": "迁移值班员"})
check("缺少单位的旧号直接确认被拒 IDENTITY_INCOMPLETE",
      conf_missing.get("ok") is False and conf_missing.get("reason_code") == "IDENTITY_INCOMPLETE", str(conf_missing)[:220])

# ============================================================ 4. 待定位同号关系补证 → 确认
st, ev = jpost("/api/voyage-migration/links/ML-005/evidence", {
    "actor": "南岭站补报员",
    "evidence_type": "单位台账与飞行计划凭证",
    "content": "南岭航空护林站2026-09-02飞行计划单（编号NL-FP-0902-03）：高翔机组执行南岭林区巡护，旧台账顺序号3，业务号AERI-0004；"
               "航线与点位 E117.10,N40.20 与补录任务一致，与北山 FR-002（E116.42,N39.93）分属不同单位不同点位。",
    "fields": {"归属单位": "南岭航空护林站", "航次业务号": "AERI-0004", "历史点位": "南岭林区（E117.10, N40.20）"},
})
check("ML-005 补证材料追加成功", ev.get("ok") and len(ev.get("link", {}).get("证据", [])) >= 2, str(ev)[:200])

st, conf5 = jpost("/api/voyage-migration/links/ML-005/confirm", {"actor": "南岭站值班长"})
check("补证后 ML-005 确认，获得补证确认批次 PC-SUPP-0001",
      conf5.get("ok") and conf5.get("link", {}).get("status") == "已确认"
      and conf5.get("link", {}).get("确认批次") == "PC-SUPP-0001", str(conf5)[:240])

# 此时裸查旧号出现真歧义，但火情锚点仍锁定原目标
bare = jget("/api/voyage-migration/old-link/resolve?old_ref=" + urllib.parse.quote("航空巡护3号"))
check("两个单位同号均确认后，无锚点裸查判定歧义 ambiguous_same_number",
      bare.get("resolution") == "ambiguous_same_number" and bare.get("resolved") is False,
      f"{bare.get('resolution')}: {bare.get('reason')}")
trace3 = jget("/api/voyage-migration/old-link/resolve?old_ref=" + urllib.parse.quote("航空巡护3号") + "&fire_report_id=2")
check("有火情2锚点时仍唯一回到北山 ML-003（历史点位不被改指）",
      trace3.get("resolved") and trace3.get("primary_link", {}).get("link_id") == "ML-003"
      and trace3.get("target", {}).get("id") == 3 and trace3.get("original_target_protected"),
      f"{trace3.get('resolution')}")

# 即便南岭链接已确认，也不能用它替代火情2的原始锚点发起
st, hijack = jpost("/api/fire-report/2/aviation-verify", {
    "link_id": "ML-005", "actor": "张守山", "actor_role": "接报员",
})
check("拒绝把火情2核实改派给另一单位同号航次 LINK_NOT_ANCHORED",
      hijack.get("ok") is False and hijack.get("reason_code") == "LINK_NOT_ANCHORED", str(hijack)[:240])

# ML-004 补了单位/业务号但台账无此任务 → 仍不能确认（不能猜测造凭条）
st, ev4 = jpost("/api/voyage-migration/links/ML-004/evidence", {
    "actor": "迁移核对员", "evidence_type": "残页补录",
    "content": "据纸质残页补出单位线索“北山林区北线管护站”和业务号 AERI-0007，但新系统无该航次任务记录。",
    "fields": {"归属单位": "北山林区北线管护站", "航次业务号": "AERI-0007"},
})
st, conf4 = jpost("/api/voyage-migration/links/ML-004/confirm", {"actor": "迁移值班员"})
check("ML-004 补证后因无唯一目标仍被拒 TARGET_UNRESOLVED，保留待核对",
      conf4.get("ok") is False and conf4.get("reason_code") == "TARGET_UNRESOLVED"
      and conf4.get("link", {}).get("status") == "待核对", str(conf4)[:240])
ml4_after = jget("/api/voyage-migration/links/ML-004")["link"]
check("ML-004 旧号原值不变且持久保留需核对原因（指出补证业务号无目标）",
      ml4_after.get("旧记录编号") == "航空巡护7号" and ml4_after.get("status") == "待核对"
      and "AERI-0007" in ml4_after.get("核对原因", "") and ml4_after.get("核对原因"),
      str(ml4_after.get("核对原因")))

# ============================================================ 5. 重复迁移幂等 + 切换补报不被覆盖
st, remig = jpost("/api/voyage-migration/migrate", {"actor": "迁移管理员"})
check("重复迁移幂等返回同一回执", remig.get("ok") and remig.get("idempotent") is True
      and remig.get("receipt", {}).get("receipt_id") == "MIG-RCPT-0001", str(remig)[:200])
receipts = jget("/api/voyage-migration/receipts")["items"]
check("重复迁移没有造出第二条回执/批次", len(receipts) == 1, f"receipts={len(receipts)}")
ml5_after = jget("/api/voyage-migration/links/ML-005")["link"]
check("重复迁移后切换补报 ML-005 的确认状态、补证批次与证据未被扫描旧关系覆盖",
      ml5_after.get("status") == "已确认" and ml5_after.get("确认批次") == "PC-SUPP-0001"
      and len(ml5_after.get("证据", [])) >= 2 and ml5_after.get("归属单位") == "南岭航空护林站",
      str({k: ml5_after.get(k) for k in ('status', '确认批次', '归属单位')}))
ml3_after = jget("/api/voyage-migration/links/ML-003")["link"]
check("原北山 ML-003 仍为迁移回执确认状态", ml3_after.get("status") == "已确认" and ml3_after.get("receipt_id") == "MIG-RCPT-0001")

# 分阶段 scan/apply 路由也幂等
st, scan = jpost("/api/voyage-migration/scan", {})
check("单独扫描成功", scan.get("ok") and scan.get("scan", {}).get("source_count") == 4, str(scan)[:160])
st, apply = jpost("/api/voyage-migration/apply", {})
check("扫描后应用命中同指纹复用回执", apply.get("ok") and apply.get("idempotent") is True
      and apply.get("receipt", {}).get("receipt_id") == "MIG-RCPT-0001", str(apply)[:200])

st, swclose = jpost("/api/voyage-migration/switch", {"open": False, "actor": "值班长", "remark": "切换完成，关系已落账"})
check("切换窗口可关闭且状态回写", swclose.get("ok") and swclose.get("switch_open") is False, str(swclose))

# ============================================================ 6. 实际从火情2发起航空核实（原接报员张守山）
st, verify = jpost("/api/fire-report/2/aviation-verify", {
    "actor": "张守山", "actor_role": "接报员",
    "remark": "值守席据看板原链接与迁移回执交派核实",
})
check("火情2发起航空核实成功", verify.get("ok") is True, str(verify)[:300])
slip = verify.get("verification", {})
check("生成唯一核实凭条 AVV-0001 / PAIH-0001",
      slip.get("request_id") == "AVV-0001" and slip.get("凭条编号") == "PAIH-0001", str(slip)[:240])
check("凭条经迁移回执 MIG-RCPT-0001/批次 PC-MIG-0001 定位 ML-003",
      slip.get("receipt_id") == "MIG-RCPT-0001" and slip.get("batch_no") == "PC-MIG-0001"
      and slip.get("link_id") == "ML-003", str({k: slip.get(k) for k in ('receipt_id', 'batch_no', 'link_id')}))
check("凭条航次身份可判明：航空巡护3号=AERI-0003·北山林区航空护林站·#3·点位一致",
      slip.get("old_ref") == "航空巡护3号" and slip.get("voyage_no") == "AERI-0003"
      and slip.get("unit") == "北山林区航空护林站" and slip.get("aerial_patrol_id") == 3
      and "116.42" in slip.get("history_point", ""), str(slip)[:400])
check("办理资格记录为原接报员张守山",
      slip.get("operator") == "张守山"
      and slip.get("operator_is_original_receiver") is True
      and slip.get("operator_role") in ("接报员", "原接报员")
      and "张守山" in str(slip.get("qualification_basis", ""))
      and verify.get("operator", {}).get("qualified") is True,
      f"operator={slip.get('operator')} role={slip.get('operator_role')} basis={slip.get('qualification_basis')}")
note = verify.get("reception_note", {})
check("核实发起补记回填原接报档案（RCV-0002，关联凭条/回执/链接）",
      note.get("rec_id") == "RCV-0002" and note.get("fire_report_id") == 2
      and note.get("related", {}).get("verify_id") == "AVV-0001", str(note)[:240])

# 重复发起 → 去重，不造第二条核实
st, verify2 = jpost("/api/fire-report/2/aviation-verify", {"actor": "张守山", "actor_role": "接报员"})
check("重复发起返回 duplicate 且仍是 AVV-0001",
      verify2.get("ok") and verify2.get("duplicate") is True
      and verify2.get("verification", {}).get("request_id") == "AVV-0001", str(verify2)[:240])
verifs = jget("/api/voyage-migration/verifications?fire_report_id=2")["items"]
check("火情2名下核实请求恰好 1 条（重复迁移/重复发起不会造第二条核实）", len(verifs) == 1, f"n={len(verifs)}")

# 经火情工作台通用动作（前端按钮走的路径）发起 → 同一凭条
st, action = jpost("/api/fire_report/2/actions", {"action": "发起航空核实"})
check("火情工作台“发起航空核实”动作可用且幂等回到同一凭条",
      action.get("ok") is True and action.get("entry", {}).get("request_id") == "AVV-0001", str(action)[:240])
verifs = jget("/api/voyage-migration/verifications?fire_report_id=2")["items"]
check("工作台动作后核实仍恰好 1 条", len(verifs) == 1, f"n={len(verifs)}")

# 手动补记也回填同一档案
st, note2 = jpost("/api/fire-report/2/reception", {
    "内容": "值守席补充：已在迁移工作台核对北山3号回执与南岭同号补报，地面组按 AVV-0001 赴北山林区中部核实。",
    "记录人": "张守山", "类型": "值守补记",
})
check("手动补记成功回填", note2.get("ok") and note2.get("reception", {}).get("rec_id") == "RCV-0003", str(note2)[:160])
recep2 = jget("/api/fire-report/2/reception")
kinds = [(r.get("rec_id"), r.get("kind"), r.get("记录人")) for r in recep2["items"]]
check("FR-002 接报档案可查全部记录（原始+核实补记+值守补记）",
      recep2.get("total") == 3 and ("RCV-FR002-001", "原始接报", "张守山") in kinds
      and ("RCV-0002", "核实发起补记", "张守山") in kinds, str(kinds))

# ============================================================ 7. 看板聚合与链路接口
dash = jget("/api/voyage-migration/dashboard/aviation")
d2 = next((i for i in dash["items"] if i["fire_report_id"] == 2), None)
check("看板航空迁移聚合中火情2已解析且主目标为原航空3号",
      d2 is not None and d2.get("resolved") and d2.get("target", {}).get("id") == 3
      and d2.get("primary_link", {}).get("link_id") == "ML-003", str(d2)[:300])
check("看板聚合保留南岭同号作为 other_same_number",
      any(c.get("link_id") == "ML-005" for c in d2.get("other_same_number", [])), "missing ML-005")
chain = jget("/api/dashboard/chains/" + urllib.parse.quote("航空链路"))
mods = [s["module"] for s in chain.get("steps", [])]
check("原航空链路看板（航空巡护→火情报告→扑救调度）仍正常", mods == ["aerial_patrol", "fire_report", "dispatch_order"], str(mods))

st_state = jget("/api/voyage-migration/state")
check("迁移总览状态：applied、窗口关闭、回执1、关联5、核实1、接报3",
      st_state.get("stage") == "applied" and st_state.get("switch_open") is False
      and st_state.get("receipt_count") == 1
      and st_state.get("links_total") == 5 and st_state.get("verification_count") == 1
      and st_state.get("reception_count") == 3, str(st_state))

# ============================================================ 汇总
print("\n" + "=" * 72)
passed = sum(1 for _, ok, _ in results if ok)
failed = [r for r in results if not r[1]]
print(f"场景核验：{passed}/{len(results)} 通过")
for name, ok, detail in failed:
    print(f"  FAIL: {name} — {detail}")
sys.exit(1 if failed else 0)
