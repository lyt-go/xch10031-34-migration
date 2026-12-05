"""航次迁移领域服务的可执行规格（stdlib unittest，无需第三方依赖）。

运行：
    cd backend && .venv/bin/python -m unittest discover -s tests -t . -v
"""
from __future__ import annotations

import os
import tempfile
import unittest

_TMP_DIR = tempfile.mkdtemp(prefix="voyage-migration-test-")
os.environ.setdefault("WORKBENCH_DB", os.path.join(_TMP_DIR, "test.sqlite3"))

from app.services.voyage_migration import parse_old_ref, voyage_service  # noqa: E402


class VoyageMigrationSpec(unittest.TestCase):
    def test_parse_old_ref_forms(self):
        self.assertEqual(parse_old_ref("航空巡护3号")["seq"], 3)
        self.assertEqual(parse_old_ref("#3")["canonical"], "航空巡护3号")
        self.assertEqual(parse_old_ref("3")["canonical"], "航空巡护3号")
        # 航次业务号不应当作旧序号解析
        self.assertIsNone(parse_old_ref("AERI-0003")["seq"])

    def test_full_migration_safety_scenario(self):
        svc = voyage_service

        # 1. 首次迁移：北山3号确认到 aerial#3；缺单位的7号待核对。
        mig = svc.migrate(actor="张守山")
        self.assertTrue(mig["ok"])
        self.assertFalse(mig["idempotent"])
        receipt = mig["receipt"]
        self.assertEqual(receipt["receipt_id"], "MIG-RCPT-0001")
        self.assertEqual(receipt["confirmed_count"], 3)
        self.assertEqual(receipt["pending_count"], 1)

        hero = next(l for l in svc.list_links(old_ref="航空巡护3号")
                    if l["归属单位"] == "北山林区航空护林站")
        self.assertEqual(hero["link_id"], "ML-003")
        self.assertEqual(hero["status"], "已确认")
        self.assertEqual(hero["target_id"], 3)

        missing = next(l for l in svc.list_links() if l["旧记录编号"] == "航空巡护7号")
        self.assertEqual(missing["status"], "待核对")
        self.assertIn("归属单位缺失", missing["核对原因"])
        self.assertEqual(missing["旧记录编号"], "航空巡护7号")  # 原值保留

        # 2. 重复迁移幂等：同一回执，无第二条批次。
        again = svc.migrate()
        self.assertTrue(again["idempotent"])
        self.assertEqual(again["receipt"]["receipt_id"], receipt["receipt_id"])
        self.assertEqual(len(svc.list_receipts()), 1)

        # 3. 切换窗口补录南岭同号任务关联（待确认，source_id 为空）。
        svc.set_switch(True, actor="值班长")
        assoc = svc.add_association({
            "旧记录编号": "航空巡护3号",
            "归属单位": "南岭航空护林站",
            "航次业务号": "AERI-0004",
            "aerial_patrol_id": 4,  # 测试库种子只有 1-3；先直接造一条航空记录
        }, actor="南岭补报员")
        # aerial#4 尚不存在时应被拒绝，证明不会凭空挂目标。
        self.assertFalse(assoc["ok"])
        self.assertEqual(assoc["reason_code"], "TARGET_NOT_FOUND")

        from app.store import store
        with store.edit("aerial_patrol") as rows:
            rows.append({
                "id": 4, "status": "已完成", "pending": False, "abnormal": False,
                "任务编号": "AERI-0004", "归属单位": "南岭航空护林站",
                "巡护区域": "南岭林区", "飞行路线": "南岭机场→南线→北线→机场",
                "飞行时长": "2.2小时", "发现情况": "例行巡护", "飞行员": "高翔",
                "飞行日期": "2026-09-02", "备注说明": "另一单位同号任务", "_cross_refs": {},
            })
        assoc = svc.add_association({
            "旧记录编号": "航空巡护3号",
            "归属单位": "南岭航空护林站",
            "航次业务号": "AERI-0004",
            "aerial_patrol_id": 4,
            "历史点位": "南岭林区（E117.10, N40.20）",
        }, actor="南岭补报员")
        self.assertTrue(assoc["ok"], assoc)
        other = assoc["link"]
        self.assertEqual(other["link_id"], "ML-005")
        self.assertEqual(other["status"], "待确认")
        self.assertIsNone(other["source_id"])

        # 4. 未确认同号链接不能出凭条。
        blocked = svc.initiate_verification(2, {"link_id": "ML-005", "actor": "张守山"})
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["reason_code"], "VOYAGE_NOT_CONFIRMED")
        self.assertEqual(len(svc.list_verifications(fire_report_id=2)), 0)

        # 资格闸门。
        bad_actor = svc.initiate_verification(2, {"actor": "路人", "actor_role": "群众"})
        self.assertFalse(bad_actor["ok"])
        self.assertEqual(bad_actor["reason_code"], "OPERATOR_NOT_QUALIFIED")

        # 5. 补证 + 确认南岭链接。
        ev = svc.add_evidence("ML-005", {
            "evidence_type": "飞行计划凭证",
            "content": "南岭站 NL-FP-0902-03，高翔机组，旧号3，业务号AERI-0004，点位E117.10,N40.20",
        }, actor="南岭值班长")
        self.assertTrue(ev["ok"])
        confirmed = svc.confirm_link("ML-005", {"actor": "南岭值班长"})
        self.assertTrue(confirmed["ok"], confirmed)
        self.assertEqual(confirmed["link"]["status"], "已确认")
        self.assertEqual(confirmed["link"]["确认批次"], "PC-SUPP-0001")

        # 缺单位的 ML-004 无法确认。
        self.assertFalse(svc.confirm_link("ML-004", {"actor": "x"})["ok"])

        # 6. 重复迁移不得覆盖切换补报结果。
        svc.migrate()
        ml5 = svc.get_link("ML-005")["link"]
        self.assertEqual(ml5["status"], "已确认")
        self.assertEqual(ml5["确认批次"], "PC-SUPP-0001")
        self.assertGreaterEqual(len(ml5["证据"]), 2)
        self.assertEqual(len(svc.list_receipts()), 1)

        # 7. 锚点查证始终回到北山 ML-003；裸查为歧义。
        anchored = svc.resolve_old_ref("航空巡护3号", fire_report_id=2)
        self.assertTrue(anchored["resolved"])
        self.assertEqual(anchored["primary_link"]["link_id"], "ML-003")
        self.assertEqual(anchored["target"]["id"], 3)
        self.assertTrue(anchored["original_target_protected"])
        bare = svc.resolve_old_ref("航空巡护3号")
        self.assertEqual(bare["resolution"], "ambiguous_same_number")

        # 已确认的他单位同号链接也不能替代火情2原锚点。
        hijack = svc.initiate_verification(2, {"link_id": "ML-005", "actor": "张守山"})
        self.assertFalse(hijack["ok"])
        self.assertEqual(hijack["reason_code"], "LINK_NOT_ANCHORED")

        # 8. 原接报员张守山从火情2发起核实 → 凭条 + 接报补记。
        ok = svc.initiate_verification(2, {"actor": "张守山", "actor_role": "接报员"})
        self.assertTrue(ok["ok"], ok)
        slip = ok["verification"]
        self.assertEqual(slip["request_id"], "AVV-0001")
        self.assertEqual(slip["link_id"], "ML-003")
        self.assertEqual(slip["receipt_id"], "MIG-RCPT-0001")
        self.assertEqual(slip["voyage_no"], "AERI-0003")
        self.assertEqual(slip["unit"], "北山林区航空护林站")
        self.assertTrue(slip["operator_is_original_receiver"])
        self.assertEqual(ok["reception_note"]["fire_report_id"], 2)

        # 9. 重复发起去重。
        dup = svc.initiate_verification(2, {"actor": "张守山", "actor_role": "接报员"})
        self.assertTrue(dup["ok"])
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["verification"]["request_id"], "AVV-0001")
        self.assertEqual(len(svc.list_verifications(fire_report_id=2)), 1)

        # 10. 手动补记回填原接报档案。
        note = svc.append_reception(2, {"内容": "测试补记", "记录人": "张守山"})
        self.assertTrue(note["ok"])
        entries = svc.list_receptions(2)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0]["rec_id"], "RCV-FR002-001")


if __name__ == "__main__":
    unittest.main(verbosity=2)
