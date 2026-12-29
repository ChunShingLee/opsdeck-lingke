import asyncio
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from Channel.pinduoduo.utils.API.commerce_manager import CommerceManager
from database.commerce_service import CommerceService
from database.db_manager import DatabaseManager
from database.models import AfterSalesCase, AppealCase, CommerceWorkItem, OrderRecord, ServiceTicket


class MemoryCredentialStore:
    def new_reference(self): return "commerce-test-ref"
    def put(self, reference, credentials): pass
    def get(self, reference): raise RuntimeError("not needed")
    def delete(self, reference): pass
    def exists(self, reference): return False


class CommerceResponseContractTests(unittest.TestCase):
    def test_success_true_accepts_pdd_success_error_code(self):
        result = CommerceManager._result(
            {"success": True, "errorCode": 1000000, "errorMsg": None, "result": {"list": []}},
            "/test",
        )
        self.assertEqual({"list": []}, result)

    def test_failure_code_without_success_raises(self):
        with self.assertRaises(Exception):
            CommerceManager._result(
                {"errorCode": 43001, "errorMsg": "会话已过期", "result": {}},
                "/test",
            )


class CommerceNormalizationTests(unittest.TestCase):
    def test_order_normalization_masks_buyer_and_drops_contact_fields(self):
        row = CommerceManager._normalize_order({
            "order_sn": "ORDER-1", "nickname": "测试买家甲", "mobile": "13800000000",
            "address": "不应保存", "goods_name": "测试商品", "goods_price": 1999,
            "order_time": 1784000000,
        })
        self.assertEqual("ORDER-1", row["external_id"])
        self.assertNotEqual("测试买家甲", row["buyer_alias"])
        self.assertNotIn("mobile", row)
        self.assertNotIn("address", row)
        self.assertEqual(1999, row["goods_amount"])

    def test_order_normalization_preserves_zero_code_and_platform_status_name(self):
        row = CommerceManager._normalize_order({
            "order_sn": "ORDER-ZERO",
            "order_status": 0,
            "order_status_str": "待付款",
            "shipping_status": 0,
        })
        self.assertEqual("0", row["status"])
        self.assertEqual("待付款", row["status_name"])
        self.assertEqual("0", row["shipping_status"])

    def test_free_text_redacts_common_contact_and_identity_pii(self):
        row = CommerceManager._normalize_after_sales({
            "id": "AS-PII", "afterSalesTitle": "联系 13800138000",
            "afterSalesReasonDesc": "邮箱 buyer@example.com，证件 11010519491231002X",
            "goodsName": "测试商品 13900139000",
        })
        serialized = repr(row)
        self.assertNotIn("13800138000", serialized)
        self.assertNotIn("buyer@example.com", serialized)
        self.assertNotIn("11010519491231002X", serialized)
        self.assertNotIn("13900139000", serialized)
        self.assertIn("已脱敏", serialized)

    def test_browser_transport_receives_exact_pagination_and_reconsideration_payload(self):
        manager = CommerceManager.__new__(CommerceManager)
        manager._get_account_credentials = Mock(return_value=("profile-only", "unused"))
        captured = {}

        async def fake_capture(profile_name, endpoint_path, referer_path, *, request_payload=None, timeout_ms=45000):
            captured.update({
                "profile": profile_name,
                "endpoint": endpoint_path,
                "referer": referer_path,
                "payload": request_payload,
            })
            return {"result": {}}

        def run_now(coro, timeout):
            return asyncio.run(coro)

        with patch("Channel.pinduoduo.pdd_login.capture_merchant_api_response", new=fake_capture), patch(
            "utils.async_helper.run_async_in_thread", side_effect=run_now
        ):
            manager._browser_response(
                "/auncel/mms/appeal/queryCanAppealInfoList",
                "/orders/appeals/aftersale/order",
                {"pageIndex": 2, "pageSize": 25, "csmExpReconsiderTabType": 1},
            )

        self.assertEqual(2, captured["payload"]["pageIndex"])
        self.assertEqual(25, captured["payload"]["pageSize"])
        self.assertEqual(1, captured["payload"]["csmExpReconsiderTabType"])

    def test_after_sales_and_appeal_deadlines_are_normalized(self):
        after = CommerceManager._normalize_after_sales({
            "id": "AS-1", "orderSn": "ORDER-1", "expireRemainTime": 3600,
            "actions": [{"name": "提交举证"}], "goodsName": "测试商品",
            "expireActionDesc": "${time}未处理，系统将自动退款",
        })
        appeal = CommerceManager._normalize_appeal({
            "afterSalesId": "AS-1", "orderSn": "ORDER-1", "ticketSn": "T-1",
            "expireRemainTime": 7200, "subAppealForbiddenReasonDescMap": "请补充举证图片",
        }, "reconsideration")
        self.assertIsInstance(after["deadline_at"], datetime)
        self.assertIn("提交举证", after["available_actions"])
        self.assertEqual("到期未处理，系统将自动退款", after["deadline_action"])
        self.assertTrue(appeal["reconsideration"])
        self.assertTrue(appeal["evidence_required"])
        self.assertIsInstance(appeal["deadline_at"], datetime)


class CommercePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(str(Path(self.temp.name) / "commerce.db"), credential_store=MemoryCredentialStore(), migrate_legacy_credentials=False)
        self.service = CommerceService()
        self.patch = patch("database.commerce_service.db_manager", self.manager)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_latest_sync_overview_exposes_status_time_and_errors(self):
        self.service.record_sync("shop-1", "orders", fetched=3, stored=3, status="success")
        self.service.record_sync("shop-1", "after_sales", fetched=0, stored=0, status="failed", error="cookie expired")
        overview = self.service.latest_sync_overview()
        self.assertEqual("success", overview["orders"]["status"])
        self.assertEqual(3, overview["orders"]["fetched"])
        self.assertIsNotNone(overview["orders"]["finished_at"])
        self.assertEqual("failed", overview["after_sales"]["status"])
        self.assertEqual("cookie expired", overview["after_sales"]["error"])
        self.assertEqual("never", overview["tickets"]["status"])
        scoped = self.service.latest_sync_overview(shop_id="shop-2")
        self.assertEqual("never", scoped["orders"]["status"])

    def test_all_resource_upserts_are_idempotent_and_shop_scoped(self):
        now = datetime.now()
        self.assertEqual(1, self.service.upsert_orders("shop-1", [{"external_id": "O-1", "status": "pending", "goods_name": "A", "synced_at": now}]))
        self.assertEqual(1, self.service.upsert_orders("shop-1", [{"external_id": "O-1", "status": "shipped", "goods_name": "A", "synced_at": now}]))
        self.service.upsert_orders("shop-2", [{"external_id": "O-2", "status": "pending", "synced_at": now}])
        self.service.upsert_after_sales("shop-1", [{"external_id": "AS-1", "order_external_id": "O-1", "status": "wait", "synced_at": now}])
        self.service.upsert_tickets("shop-1", [{"external_id": "T-1", "order_external_id": "O-1", "status": "open", "synced_at": now}])
        self.service.upsert_appeals("shop-1", [{"external_id": "A-1", "appeal_kind": "aftersales", "order_external_id": "O-1", "synced_at": now}])
        with self.manager.session_scope() as session:
            self.assertEqual(2, session.query(OrderRecord).count())
            self.assertEqual(1, session.query(AfterSalesCase).count())
            self.assertEqual(1, session.query(ServiceTicket).count())
            self.assertEqual(1, session.query(AppealCase).count())
        rows = self.service.list_orders(allowed_shop_ids={"shop-1"})
        self.assertEqual(["O-1"], [row["external_id"] for row in rows])
        self.assertEqual("shipped", rows[0]["status"])

    def test_platform_codes_and_readable_names_round_trip_with_conservative_fallbacks(self):
        now = datetime.now()
        self.service.upsert_orders("shop-1", [{
            "external_id": "O-DISPLAY",
            "status": "0",
            "status_name": "待付款",
            "shipping_status": "1",
            "shipping_status_name": "待发货",
            "synced_at": now,
        }])
        self.service.upsert_after_sales("shop-1", [{
            "external_id": "AS-CODE",
            "status": "11",
            "synced_at": now,
        }])
        self.service.upsert_tickets("shop-1", [{
            "external_id": "T-DISPLAY",
            "business_type": "3",
            "business_type_name": "售后服务",
            "status": "2",
            "display_status": "待商家回复",
            "service_domain": "refund",
            "service_domain_name": "退款售后",
            "synced_at": now,
        }])
        self.service.upsert_appeals("shop-1", [{
            "external_id": "A-DISPLAY",
            "appeal_kind": "aftersales",
            "after_sales_status": "7",
            "after_sales_status_name": "等待申诉材料",
            "synced_at": now,
        }])

        order = self.service.list_orders(shop_id="shop-1")[0]
        self.assertEqual("0", order["status"])
        self.assertEqual("待付款", order["status_name"])
        self.assertEqual("待付款", order["status_display"])
        self.assertEqual("待发货", order["shipping_status_display"])

        after_sales = self.service.list_after_sales(shop_id="shop-1")[0]
        self.assertEqual("11", after_sales["status"])
        self.assertIsNone(after_sales["status_name"])
        self.assertEqual("售后状态（代码 11）", after_sales["status_display"])

        ticket = self.service.list_tickets(shop_id="shop-1")[0]
        self.assertEqual("待商家回复", ticket["status_display"])
        self.assertEqual("退款售后", ticket["service_domain_display"])
        self.assertEqual("售后服务", ticket["business_type_display"])

        appeal = self.service.list_appeals(shop_id="shop-1")[0]
        self.assertEqual("等待申诉材料", appeal["after_sales_status_display"])
        self.assertEqual("等待申诉材料", appeal["status_display"])

        workbench = {
            (row["resource_type"], row["external_id"]): row
            for row in self.service.list_workbench(shop_id="shop-1")
        }
        self.assertEqual("售后状态（代码 11）", workbench[("after_sales", "AS-CODE")]["source_status"])
        self.assertEqual("待商家回复", workbench[("ticket", "T-DISPLAY")]["source_status"])

    def _seed_workbench(self):
        now = datetime.now()
        self.service.upsert_after_sales("shop-1", [{
            "external_id": "AS-OVERDUE", "order_external_id": "O-1", "status": "wait_merchant",
            "goods_name": "超时售后商品", "deadline_at": now - timedelta(minutes=5),
            "available_actions": ["提交举证"], "synced_at": now,
        }])
        self.service.upsert_tickets("shop-1", [{
            "external_id": "T-PUNISH", "order_external_id": "O-2", "status": "open",
            "title": "处罚风险工单", "punished": True, "deadline_at": now + timedelta(hours=48),
            "synced_at": now,
        }])
        self.service.upsert_appeals("shop-1", [{
            "external_id": "A-EVIDENCE", "appeal_kind": "aftersales", "order_external_id": "O-3",
            "reason": "需要举证", "evidence_required": True, "deadline_at": now + timedelta(hours=12),
            "synced_at": now,
        }, {
            "external_id": "R-1", "appeal_kind": "reconsideration", "reconsideration": True,
            "order_external_id": "O-4", "reason": "补充复议证据", "synced_at": now,
        }])
        self.service.upsert_after_sales("shop-2", [{
            "external_id": "AS-OTHER", "order_external_id": "O-X", "status": "wait",
            "goods_name": "其他店铺", "synced_at": now,
        }])

    def test_workbench_table_and_unsaved_queue_merge_are_shop_scoped(self):
        self._seed_workbench()
        self.assertEqual("commerce_work_items", CommerceWorkItem.__tablename__)
        with self.manager.session_scope() as session:
            self.assertEqual(0, session.query(CommerceWorkItem).count())
        rows = self.service.list_workbench(allowed_shop_ids={"shop-1"})
        self.assertEqual(4, len(rows))
        self.assertEqual(
            {"after_sales", "ticket", "appeal", "reconsideration"},
            {row["resource_type"] for row in rows},
        )
        self.assertTrue(all(row["id"] is None and row["workflow_status"] == "new" for row in rows))
        self.assertTrue(all(row["shop_id"] == "shop-1" for row in rows))
        self.assertEqual([], self.service.list_workbench(allowed_shop_ids={"shop-2"}, shop_id="shop-1"))

    def test_workbench_priority_accounts_for_deadline_punishment_and_evidence(self):
        self._seed_workbench()
        rows = {row["external_id"]: row for row in self.service.list_workbench(shop_id="shop-1")}
        self.assertEqual("urgent", rows["AS-OVERDUE"]["priority"])
        self.assertGreaterEqual(rows["AS-OVERDUE"]["priority_score"], 135)
        self.assertEqual("high", rows["T-PUNISH"]["priority"])
        self.assertGreaterEqual(rows["T-PUNISH"]["priority_score"], 70)
        self.assertEqual("high", rows["A-EVIDENCE"]["priority"])
        self.assertTrue(rows["A-EVIDENCE"]["evidence_required"])

    def test_workbench_save_is_idempotent_and_round_trips_operator_state(self):
        self._seed_workbench()
        payload = {
            "workflow_status": "collecting_evidence", "priority_override": "high",
            "assignee": "售后主管", "next_action": "补齐物流凭证后复核",
            "draft_text": "拟处理说明，仅作为内部草稿。", "internal_note": "需在今日完成",
            "evidence_checklist": [
                {"label": "物流凭证", "checked": True},
                {"label": "聊天记录", "checked": False},
            ],
        }
        first = self.service.save_work_item("shop-1", "after_sales", "AS-OVERDUE", payload, actor="manager")
        second = self.service.save_work_item("shop-1", "after_sales", "AS-OVERDUE", {**payload, "assignee": "值班主管"}, actor="manager")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual("值班主管", second["assignee"])
        self.assertEqual("collecting_evidence", second["workflow_status"])
        self.assertEqual("high", second["priority"])
        self.assertEqual(1, second["evidence_completed"])
        self.assertEqual(2, second["evidence_total"])
        self.assertEqual("拟处理说明，仅作为内部草稿。", second["draft_text"])
        with self.manager.session_scope() as session:
            self.assertEqual(1, session.query(CommerceWorkItem).count())
            row = session.query(CommerceWorkItem).one()
            self.assertEqual("manager", row.created_by)
            self.assertEqual("manager", row.updated_by)

    def test_workbench_preview_is_safe_deterministic_and_requires_completed_draft(self):
        self._seed_workbench()
        with self.assertRaisesRegex(ValueError, "先保存"):
            self.service.preview_work_item("shop-1", "appeal", "A-EVIDENCE")
        saved = self.service.save_work_item("shop-1", "appeal", "A-EVIDENCE", {
            "workflow_status": "collecting_evidence",
            "evidence_checklist": [{"label": "订单证据", "checked": False}],
        })
        blocked = self.service.preview_work_item("shop-1", "appeal", "A-EVIDENCE", action_type="appeal_review")
        self.assertEqual(64, len(blocked["preview_key"]))
        int(blocked["preview_key"], 16)
        self.assertFalse(blocked["can_handoff"])
        self.assertFalse(blocked["can_submit"])
        self.assertFalse(blocked["safety"]["production_mutation_enabled"])
        self.assertIn("尚未填写", " ".join(blocked["blocking_reasons"]))
        self.assertIn("未完成", " ".join(blocked["blocking_reasons"]))
        ready = self.service.save_work_item("shop-1", "appeal", "A-EVIDENCE", {
            "workflow_status": "draft_ready", "draft_text": "申诉草稿",
            "evidence_checklist": [{"label": "订单证据", "checked": True}],
        })
        preview1 = self.service.preview_work_item("shop-1", "appeal", "A-EVIDENCE", action_type="appeal_review")
        preview2 = self.service.preview_work_item("shop-1", "appeal", "A-EVIDENCE", action_type="appeal_review")
        self.assertEqual(preview1["preview_key"], preview1["idempotency_key"])
        self.assertEqual(preview1["preview_key"], preview2["preview_key"])
        self.assertTrue(preview1["can_handoff"])
        self.assertEqual([], preview1["blocking_reasons"])
        self.assertIn("mms.pinduoduo.com", preview1["official_url"])
        self.assertEqual(saved["id"], ready["id"])

    def test_workbench_batch_triage_updates_internal_fields_without_platform_mutation(self):
        self._seed_workbench()
        first = self.service.save_work_item(
            "shop-1", "after_sales", "AS-OVERDUE",
            {
                "workflow_status": "new",
                "assignee": None,
                "draft_text": "草稿应保留",
                "internal_note": "原备注",
                "evidence_checklist": [{"label": "订单与售后事实", "checked": True}],
            },
            actor="ops",
        )
        second = self.service.save_work_item(
            "shop-1", "ticket", "T-PUNISH",
            {
                "workflow_status": "new",
                "assignee": "旧负责人",
                "draft_text": "工单草稿",
                "evidence_checklist": [{"label": "平台工单原文", "checked": False}],
            },
            actor="ops",
        )
        result = self.service.batch_triage_work_items(
            [
                {"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-OVERDUE"},
                {"shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-PUNISH"},
                {"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "MISSING"},
            ],
            patch={
                "assignee": "售后值班",
                "priority_override": "high",
                "workflow_status": "collecting_evidence",
                "append_internal_note": "晚班统一分诊",
            },
            actor="manager-1",
        )
        self.assertEqual(3, result["total"])
        self.assertEqual(2, result["updated"])
        self.assertEqual(1, result["failed"])
        self.assertFalse(result["platform_mutated"])
        self.assertFalse(result["can_submit"])
        self.assertIn("assignee", result["patch_fields"])

        as_item = self.service.get_work_item("shop-1", "after_sales", "AS-OVERDUE")
        t_item = self.service.get_work_item("shop-1", "ticket", "T-PUNISH")
        self.assertEqual("售后值班", as_item["assignee"])
        self.assertEqual("售后值班", t_item["assignee"])
        self.assertEqual("high", as_item["priority_override"])
        self.assertEqual("collecting_evidence", as_item["workflow_status"])
        self.assertEqual("草稿应保留", as_item["draft_text"])
        self.assertIn("晚班统一分诊", as_item["internal_note"] or "")
        self.assertIn("[批量分诊]", as_item["internal_note"] or "")
        self.assertIn("原备注", as_item["internal_note"] or "")

        with self.assertRaises(ValueError):
            self.service.batch_triage_work_items(
                [{"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-OVERDUE"}],
                patch={"workflow_status": "awaiting_official"},
            )
        with self.assertRaises(ValueError):
            self.service.batch_triage_work_items([], patch={"assignee": "x"})


    def test_confirm_official_handoff_success_and_never_submits(self):
        self._seed_workbench()
        self.service.save_work_item(
            "shop-1",
            "appeal",
            "A-EVIDENCE",
            {
                "workflow_status": "draft_ready",
                "draft_text": "申诉草稿",
                "evidence_checklist": [{"label": "订单证据", "checked": True}],
            },
            actor="tester",
        )
        preview = self.service.preview_work_item(
            "shop-1", "appeal", "A-EVIDENCE", action_type="official_review"
        )
        self.assertTrue(preview["can_handoff"])
        confirmed = self.service.confirm_official_handoff(
            "shop-1",
            "appeal",
            "A-EVIDENCE",
            preview_key=preview["preview_key"],
            actor="tester",
        )
        self.assertEqual("awaiting_official", confirmed["workflow_status"])
        self.assertFalse(confirmed["can_submit"])
        self.assertFalse(confirmed["platform_mutated"])
        self.assertFalse(confirmed["safety"]["production_mutation_enabled"])
        self.assertIn("mms.pinduoduo.com", confirmed["official_url"])
        item = confirmed["item"]
        self.assertEqual("awaiting_official", item["workflow_status"])
        self.assertIn("半自动确认", item.get("internal_note") or "")

    def test_confirm_official_handoff_rejects_bad_key_and_incomplete_evidence(self):
        self._seed_workbench()
        self.service.save_work_item(
            "shop-1",
            "after_sales",
            "AS-OVERDUE",
            {
                "workflow_status": "collecting_evidence",
                "draft_text": "草稿",
                "evidence_checklist": [{"label": "聊天记录", "checked": False}],
            },
            actor="tester",
        )
        with self.assertRaisesRegex(ValueError, "安全预览"):
            self.service.confirm_official_handoff(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                preview_key="a" * 64,
                actor="tester",
            )
        preview = self.service.preview_work_item(
            "shop-1", "after_sales", "AS-OVERDUE", action_type="official_review"
        )
        self.assertFalse(preview["can_handoff"])
        with self.assertRaisesRegex(ValueError, "举证|草稿"):
            self.service.confirm_official_handoff(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                preview_key=preview["preview_key"],
                actor="tester",
            )
        # Complete evidence then edit draft after preview -> save clears preview marker
        self.service.save_work_item(
            "shop-1",
            "after_sales",
            "AS-OVERDUE",
            {
                "workflow_status": "draft_ready",
                "draft_text": "完整草稿",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )
        good_preview = self.service.preview_work_item(
            "shop-1", "after_sales", "AS-OVERDUE", action_type="official_review"
        )
        self.service.save_work_item(
            "shop-1",
            "after_sales",
            "AS-OVERDUE",
            {
                "workflow_status": "draft_ready",
                "draft_text": "被改动后的草稿",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )
        with self.assertRaisesRegex(ValueError, "安全预览|变更|失效|不匹配"):
            self.service.confirm_official_handoff(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                preview_key=good_preview["preview_key"],
                actor="tester",
            )
        # Fresh preview + wrong key
        fresh = self.service.preview_work_item(
            "shop-1", "after_sales", "AS-OVERDUE", action_type="official_review"
        )
        with self.assertRaisesRegex(ValueError, "不匹配|失效"):
            self.service.confirm_official_handoff(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                preview_key="b" * 64,
                actor="tester",
            )
        self.assertTrue(fresh["can_handoff"])

    def test_persistence_schema_contains_no_raw_payload_or_contact_fields(self):
        forbidden = {"raw_data", "raw_payload", "mobile", "phone", "address", "cookies", "password"}
        for model in (OrderRecord, AfterSalesCase, ServiceTicket, AppealCase, CommerceWorkItem):
            self.assertTrue(forbidden.isdisjoint({column.name for column in model.__table__.columns}))

    def test_additive_display_schema_upgrade_keeps_legacy_table_and_rows(self):
        legacy_path = Path(self.temp.name) / "legacy-commerce.db"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                "CREATE TABLE order_records (id INTEGER PRIMARY KEY, shop_raw_id VARCHAR(100), external_id VARCHAR(160), status VARCHAR(80))"
            )
            connection.execute(
                "INSERT INTO order_records (id, shop_raw_id, external_id, status) VALUES (1, 'shop-old', 'O-OLD', '0')"
            )
        legacy = DatabaseManager(
            str(legacy_path),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        with legacy.engine.connect() as connection:
            columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(order_records)")}
            count = connection.exec_driver_sql("SELECT COUNT(*) FROM order_records").scalar_one()
        self.assertIn("status_name", columns)
        self.assertIn("shipping_status_name", columns)
        self.assertIn("fulfillment_status_name", columns)
        self.assertEqual(1, count)


    def test_record_work_item_result_closes_in_system_loop_without_platform_mutation(self):
        self._seed_workbench()
        self.service.save_work_item(
            "shop-1", "after_sales", "AS-OVERDUE",
            {
                "workflow_status": "awaiting_official",
                "assignee": "值班",
                "draft_text": "已准备回复",
                "internal_note": "交接中",
                "evidence_checklist": [{"label": "订单与售后事实", "checked": True}],
            },
            actor="manager",
        )
        result = self.service.record_work_item_result(
            "shop-1", "after_sales", "AS-OVERDUE",
            workflow_status="official_submitted",
            result_note="已在官方后台提交举证",
            actor="manager",
        )
        self.assertFalse(result["can_submit"])
        self.assertFalse(result["platform_mutated"])
        self.assertEqual("official_submitted", result["workflow_status"])
        self.assertEqual("已在官方后台提交举证", result["result_note"])
        item = result["item"]
        self.assertEqual("official_submitted", item["workflow_status"])
        self.assertEqual("已在官方后台提交举证", item["result_note"])
        self.assertIsNotNone(item["result_recorded_at"])
        self.assertEqual("manager", item["result_recorded_by"])
        self.assertIn("官方结果回填", item.get("internal_note") or "")

        closed = self.service.record_work_item_result(
            "shop-1", "after_sales", "AS-OVERDUE",
            workflow_status="closed",
            result_note="平台已结案",
            actor="manager",
        )
        self.assertEqual("closed", closed["workflow_status"])
        self.assertFalse(closed["platform_mutated"])

    def test_record_work_item_result_rejects_invalid_status(self):
        self._seed_workbench()
        self.service.save_work_item(
            "shop-1", "ticket", "T-PUNISH",
            {
                "workflow_status": "draft_ready",
                "draft_text": "草稿",
                "evidence_checklist": [{"label": "平台工单原文", "checked": True}],
            },
            actor="manager",
        )
        with self.assertRaises(ValueError):
            self.service.record_work_item_result(
                "shop-1", "ticket", "T-PUNISH",
                workflow_status="awaiting_official",
                result_note="非法",
                actor="manager",
            )


if __name__ == "__main__":
    unittest.main()
