import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from server.app import app


FORBIDDEN_PUBLIC_KEYS = {
    "password", "cookies", "cookie", "credential_ref", "raw_data", "raw_payload",
    "mobile", "phone", "address", "api_key", "access_token",
}


def assert_no_private_keys(testcase, value):
    if isinstance(value, dict):
        for key, item in value.items():
            testcase.assertNotIn(str(key).lower(), FORBIDDEN_PUBLIC_KEYS)
            assert_no_private_keys(testcase, item)
    elif isinstance(value, list):
        for item in value:
            assert_no_private_keys(testcase, item)


class CommerceHTTPTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.owner = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}
        self.agent = {"id": 2, "username": "agent", "role": "agent", "shop_ids": ["shop-1"]}
        self.manager = {"id": 3, "username": "manager", "role": "manager", "shop_ids": ["shop-1"]}
        self.headers = {"Authorization": "Bearer test-token"}

    def test_read_endpoints_return_safe_shop_scoped_envelopes(self):
        fixtures = {
            "summary": {"orders": 1, "orders_pending": 1, "after_sales": 1, "after_sales_due": 0, "tickets": 1, "tickets_due": 0, "appeals": 1, "appeals_due": 0},
            "orders": [{"external_id": "O-1", "shop_id": "shop-1", "buyer_alias": "测***甲"}],
            "after_sales": [{"external_id": "AS-1", "shop_id": "shop-1", "order_id": "O-1"}],
            "tickets": [{"external_id": "T-1", "shop_id": "shop-1", "order_id": "O-1"}],
            "appeals": [{"external_id": "A-1", "shop_id": "shop-1", "order_id": "O-1", "reconsideration": True}],
        }
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.commerce_service.summary", return_value=fixtures["summary"]
        ), patch("server.app.commerce_service.list_orders", return_value=fixtures["orders"]), patch(
            "server.app.commerce_service.list_after_sales", return_value=fixtures["after_sales"]
        ), patch("server.app.commerce_service.list_tickets", return_value=fixtures["tickets"]), patch(
            "server.app.commerce_service.list_appeals", return_value=fixtures["appeals"]
        ):
            responses = [
                self.client.get("/api/commerce/summary?shop_id=shop-1", headers=self.headers),
                self.client.get("/api/orders?shop_id=shop-1", headers=self.headers),
                self.client.get("/api/aftersales?shop_id=shop-1", headers=self.headers),
                self.client.get("/api/work-orders?shop_id=shop-1", headers=self.headers),
                self.client.get("/api/appeals?shop_id=shop-1&kind=reconsideration", headers=self.headers),
            ]
        for response in responses:
            self.assertEqual(200, response.status_code, response.text)
            assert_no_private_keys(self, response.json())

    def test_shop_isolation_blocks_unassigned_shop(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.commerce_service.list_orders"
        ) as listing:
            response = self.client.get("/api/orders?shop_id=shop-2", headers=self.headers)
        self.assertEqual(403, response.status_code)
        listing.assert_not_called()

    def test_agent_cannot_trigger_production_sync(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.sync_commerce_resource"
        ) as sync:
            response = self.client.post(
                "/api/orders/sync", headers=self.headers,
                json={"shop_id": "shop-1", "pages": 1, "page_size": 50},
            )
        self.assertEqual(403, response.status_code)
        sync.assert_not_called()

    def test_owner_sync_uses_distinct_pages_and_records_success(self):
        manager = Mock()
        manager.list_orders.side_effect = [
            {"items": [{"external_id": "O-1"}], "has_more": True},
            {"items": [{"external_id": "O-2"}], "has_more": False},
        ]
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.commerce_account_for_shop", return_value={"user_id": "internal-user"}
        ), patch("server.app.CommerceManager", return_value=manager), patch(
            "server.app.commerce_service.upsert_orders", return_value=2
        ) as upsert, patch(
            "server.app.commerce_service.record_sync", return_value={"id": 1, "status": "success", "fetched": 2, "stored": 2}
        ) as record, patch("server.app.audit"):
            response = self.client.post(
                "/api/orders/sync", headers=self.headers,
                json={"shop_id": "shop-1", "pages": 2, "page_size": 25},
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(2, response.json()["fetched"])
        # 未传 days 时不加时间窗，filters 必须是 None —— 否则会静默只同步部分订单
        manager.list_orders.assert_any_call(page=1, page_size=25, filters=None)
        manager.list_orders.assert_any_call(page=2, page_size=25, filters=None)
        upsert.assert_called_once()
        record.assert_called_once()
        assert_no_private_keys(self, response.json())

    def test_session_expiry_records_failed_sync_without_persisting_rows(self):
        manager = Mock()
        manager.list_after_sales.side_effect = RuntimeError("拼多多登录状态已失效，请重新验证账号")
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.commerce_account_for_shop", return_value={"user_id": "internal-user"}
        ), patch("server.app.CommerceManager", return_value=manager), patch(
            "server.app.commerce_service.upsert_after_sales"
        ) as upsert, patch("server.app.commerce_service.record_sync", return_value={"status": "failed"}) as record:
            response = self.client.post(
                "/api/aftersales/sync", headers=self.headers,
                json={"shop_id": "shop-1", "pages": 1, "page_size": 50},
            )
        self.assertEqual(502, response.status_code)
        upsert.assert_not_called()
        self.assertEqual("failed", record.call_args.kwargs["status"])
        self.assertEqual(0, record.call_args.kwargs["stored"])
        assert_no_private_keys(self, response.json())

    def test_workbench_is_readable_by_agent_but_write_and_preview_are_manager_only(self):
        item = {
            "id": None, "shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-1",
            "workflow_status": "new", "priority": "high", "priority_score": 80,
            "evidence_checklist": [{"label": "订单证据", "checked": False}],
        }
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.commerce_service.list_workbench", return_value=[item]
        ) as listing, patch("server.app.commerce_service.save_work_item") as saving, patch(
            "server.app.commerce_service.preview_work_item"
        ) as previewing:
            read = self.client.get("/api/commerce/workbench?shop_id=shop-1", headers=self.headers)
            write = self.client.put("/api/commerce/workbench", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-1",
                "workflow_status": "collecting_evidence", "evidence_checklist": [],
            })
            preview = self.client.post("/api/commerce/workbench/preview", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-1",
            })
        self.assertEqual(200, read.status_code, read.text)
        self.assertEqual(403, write.status_code)
        self.assertEqual(403, preview.status_code)
        listing.assert_called_once()
        saving.assert_not_called()
        previewing.assert_not_called()
        assert_no_private_keys(self, read.json())

    def test_manager_can_save_and_generate_safe_preview_without_draft_in_audit(self):
        saved = {
            "id": 1, "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
            "workflow_status": "draft_ready", "priority": "high", "priority_score": 80,
            "draft_text": "内部处理草稿", "evidence_checklist": [{"label": "工单原文", "checked": True}],
            "evidence_completed": 1, "evidence_total": 1,
        }
        preview = {
            "preview_key": "a" * 64, "idempotency_key": "a" * 64, "resource_type": "ticket",
            "external_id": "T-1", "action_type": "official_review",
            "official_url": "https://mms.pinduoduo.com/aftersales/work_order/list",
            "blocking_reasons": [], "can_handoff": True, "can_submit": False,
            "previewed_at": "2026-07-15T00:00:00",
            "safety": {"mode": "official_handoff", "production_mutation_enabled": False,
                       "explicit_second_confirmation_required": True, "reason": "写接口未验证"},
        }
        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.commerce_service.save_work_item", return_value=saved
        ) as saving, patch("server.app.commerce_service.preview_work_item", return_value=preview) as previewing, patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            saved_response = self.client.put("/api/commerce/workbench", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
                "workflow_status": "draft_ready", "priority_override": "high", "assignee": "售后主管",
                "draft_text": "内部处理草稿", "internal_note": "内部备注",
                "evidence_checklist": [{"label": "工单原文", "checked": True}],
            })
            preview_response = self.client.post("/api/commerce/workbench/preview", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
                "action_type": "official_review",
            })
        self.assertEqual(200, saved_response.status_code, saved_response.text)
        self.assertEqual(200, preview_response.status_code, preview_response.text)
        self.assertFalse(preview_response.json()["can_submit"])
        self.assertFalse(preview_response.json()["safety"]["production_mutation_enabled"])
        saving.assert_called_once()
        previewing.assert_called_once()
        serialized_audit = repr(audit_calls)
        self.assertNotIn("内部处理草稿", serialized_audit)
        self.assertNotIn("内部备注", serialized_audit)
        self.assertIn("draft_length", serialized_audit)
        assert_no_private_keys(self, saved_response.json())
        assert_no_private_keys(self, preview_response.json())

    def test_workbench_shop_isolation_blocks_unassigned_shop_before_service_call(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.commerce_service.list_workbench"
        ) as listing:
            response = self.client.get("/api/commerce/workbench?shop_id=shop-2", headers=self.headers)
        self.assertEqual(403, response.status_code)
        listing.assert_not_called()

    def test_reconsideration_sync_preserves_queue_kind(self):
        manager = Mock()
        manager.list_appeals.return_value = {"items": [], "has_more": False}
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.commerce_account_for_shop", return_value={"user_id": "internal-user"}
        ), patch("server.app.CommerceManager", return_value=manager), patch(
            "server.app.commerce_service.upsert_appeals", return_value=0
        ), patch(
            "server.app.commerce_service.record_sync", return_value={"id": 1, "status": "success", "fetched": 0, "stored": 0}
        ), patch("server.app.audit"):
            response = self.client.post(
                "/api/appeals/sync", headers=self.headers,
                json={"shop_id": "shop-1", "pages": 1, "page_size": 50, "appeal_kind": "reconsideration"},
            )
        self.assertEqual(200, response.status_code, response.text)
        manager.list_appeals.assert_called_once_with(page=1, page_size=50, kind="reconsideration")

    def test_manager_can_sync_product_knowledge_without_exposing_credentials(self):
        product_manager = {**self.manager, "shop_ids": ["123"]}
        product_sync = Mock()
        product_sync.sync_shop = AsyncMock(return_value=SimpleNamespace(
            total=3, current=3, success=2, failed=1, cancelled=False, phase="completed",
        ))
        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=product_manager), patch(
            "server.app.resolve_db_shop_id", return_value=11
        ), patch(
            "server.app.commerce_account_for_shop", return_value={"user_id": "internal-account", "cookies": "not-public"}
        ), patch("server.app.KnowledgeService"), patch(
            "server.app.ProductSyncService", return_value=product_sync
        ), patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            response = self.client.post(
                "/api/knowledge/products/sync", headers=self.headers,
                json={"shop_id": "123", "full_sync": False},
            )
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual({
            "shop_id": "123", "total": 3, "current": 3, "success": 2,
            "failed": 1, "cancelled": False, "phase": "completed",
            "platform_total": 3, "fetched": 3, "scheduled": 3,
            "skipped": 0, "invalid_items": 0,
        }, response.json())
        product_sync.sync_shop.assert_awaited_once_with(
            shop_id=123,
            shop_db_id=11,
            user_id="internal-account",
            is_full_sync=False,
        )
        assert_no_private_keys(self, response.json())
        serialized_audit = repr(audit_calls).lower()
        for secret_marker in ("not-public", "internal-account", "cookie", "token", "password"):
            self.assertNotIn(secret_marker, serialized_audit)

    def test_agent_cannot_sync_product_knowledge(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.ProductSyncService"
        ) as sync_service:
            response = self.client.post(
                "/api/knowledge/products/sync", headers=self.headers,
                json={"shop_id": "shop-1", "full_sync": False},
            )
        self.assertEqual(403, response.status_code)
        sync_service.assert_not_called()

    def test_ticket_only_permission_can_manage_ticket_but_not_after_sales(self):
        saved = {
            "id": 1, "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
            "workflow_status": "draft_ready", "priority": "high", "priority_score": 80,
            "draft_text": "ticket draft", "evidence_checklist": [],
            "evidence_completed": 0, "evidence_total": 0,
        }
        preview = {
            "preview_key": "b" * 64, "idempotency_key": "b" * 64,
            "resource_type": "ticket", "external_id": "T-1", "action_type": "official_review",
            "official_url": "https://mms.pinduoduo.com/aftersales/work_order/list",
            "blocking_reasons": [], "can_handoff": True, "can_submit": False,
            "previewed_at": "2026-07-15T00:00:00",
            "safety": {"mode": "official_handoff", "production_mutation_enabled": False,
                       "explicit_second_confirmation_required": True, "reason": "write disabled"},
        }

        def ticket_only(_role, permission):
            return permission in {"ticket.read", "ticket.manage"}

        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch("server.app.commerce_service.save_work_item", return_value=saved) as saving, patch(
            "server.app.commerce_service.preview_work_item", return_value=preview
        ) as previewing, patch("server.app.audit"):
            ticket_write = self.client.put("/api/commerce/workbench", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
                "workflow_status": "draft_ready", "evidence_checklist": [],
            })
            ticket_preview = self.client.post("/api/commerce/workbench/preview", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
            })
            aftersales_write = self.client.put("/api/commerce/workbench", headers=self.headers, json={
                "shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-1",
                "workflow_status": "draft_ready", "evidence_checklist": [],
            })
        self.assertEqual(200, ticket_write.status_code, ticket_write.text)
        self.assertEqual(200, ticket_preview.status_code, ticket_preview.text)
        self.assertEqual(403, aftersales_write.status_code)
        self.assertFalse(ticket_preview.json()["can_submit"])
        saving.assert_called_once()
        previewing.assert_called_once()

    def test_ticket_only_workbench_filters_other_resource_types(self):
        mixed = [
            {"resource_type": "after_sales", "external_id": "AS-1"},
            {"resource_type": "ticket", "external_id": "T-1"},
            {"resource_type": "appeal", "external_id": "A-1"},
            {"resource_type": "reconsideration", "external_id": "R-1"},
        ]

        def ticket_only(_role, permission):
            return permission == "ticket.read"

        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch("server.app.commerce_service.list_workbench", return_value=mixed):
            response = self.client.get("/api/commerce/workbench?shop_id=shop-1", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(["ticket"], [item["resource_type"] for item in response.json()["items"]])

    def test_ticket_only_summary_hides_other_resource_counts(self):
        full_summary = {
            "orders": 9, "after_sales": 8, "after_sales_due": 7,
            "tickets": 6, "tickets_due": 5, "appeals": 4, "appeals_due": 3,
            "evidence_required": 2, "work_items_in_progress": 1,
            "work_items_open": 1, "workbench_awaiting_official": 3,
            "workbench_second_hit": 5, "workbench_ai_suggested": 6, "workbench_runtime_hits": 7,
            "workbench_tier_auto": 4, "workbench_tier_semi_auto": 3, "workbench_tier_human_ai": 2,
        }

        def ticket_only(_role, permission):
            return permission == "ticket.read"

        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch("server.app.commerce_service.summary", return_value=full_summary):
            response = self.client.get("/api/commerce/summary?shop_id=shop-1", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        payload = response.json()
        self.assertEqual(6, payload["tickets"])
        self.assertEqual(5, payload["tickets_due"])
        for key in ("orders", "after_sales", "after_sales_due", "appeals", "appeals_due", "evidence_required", "work_items_in_progress", "work_items_open", "workbench_awaiting_official", "workbench_second_hit", "workbench_ai_suggested", "workbench_runtime_hits", "workbench_tier_auto", "workbench_tier_semi_auto", "workbench_tier_human_ai"):
            self.assertEqual(0, payload[key], key)


    def test_workbench_confirm_requires_manage_and_never_submits(self):
        confirmed = {
            "item": {
                "id": 1, "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
                "workflow_status": "awaiting_official",
            },
            "preview_key": "c" * 64,
            "official_url": "https://mms.pinduoduo.com/aftersales/work_order/list",
            "workflow_status": "awaiting_official",
            "can_submit": False,
            "platform_mutated": False,
            "safety": {
                "mode": "official_handoff_confirmed",
                "production_mutation_enabled": False,
                "explicit_second_confirmation_required": True,
                "reason": "internal only",
            },
            "collaboration_note": "半自动确认完成",
        }

        def ticket_only(_role, permission):
            return permission in {"ticket.read", "ticket.manage"}

        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch(
            "server.app.diagnosis_service.confirm_work_item_handoff", return_value=confirmed
        ) as confirming, patch("server.app.audit"):
            ok = self.client.post(
                "/api/commerce/workbench/confirm",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "ticket",
                    "external_id": "T-1",
                    "preview_key": "c" * 64,
                    "mark_action_done": True,
                },
            )
            denied = self.client.post(
                "/api/commerce/workbench/confirm",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-1",
                    "preview_key": "c" * 64,
                },
            )
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertFalse(body["can_submit"])
        self.assertFalse(body["platform_mutated"])
        self.assertEqual("awaiting_official", body["workflow_status"])
        self.assertEqual(403, denied.status_code)
        confirming.assert_called_once()


    def test_workbench_result_requires_manage_and_never_submits(self):
        recorded = {
            "item": {
                "id": 1, "shop_id": "shop-1", "resource_type": "ticket", "external_id": "T-1",
                "workflow_status": "official_submitted",
                "result_note": "已提交",
                "draft_text": "内部草稿不进审计",
            },
            "workflow_status": "official_submitted",
            "result_note": "已提交",
            "can_submit": False,
            "platform_mutated": False,
            "safety": {
                "mode": "official_result_backfill",
                "production_mutation_enabled": False,
                "explicit_second_confirmation_required": False,
                "reason": "internal only",
            },
        }
        learning = {
            "feedback_id": 91,
            "proposal_id": 92,
            "proposal_status": "pending_review",
            "memory_id": 93,
        }

        def ticket_only(_role, permission):
            return permission in {"ticket.read", "ticket.manage"}

        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch(
            "server.app.commerce_service.record_work_item_result", return_value=recorded
        ) as recording, patch(
            "server.app._record_workbench_result_learning", return_value=learning
        ) as learning_fn, patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            ok = self.client.post(
                "/api/commerce/workbench/result",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "ticket",
                    "external_id": "T-1",
                    "workflow_status": "official_submitted",
                    "result_note": "已提交",
                },
            )
            denied = self.client.post(
                "/api/commerce/workbench/result",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-1",
                    "workflow_status": "closed",
                },
            )
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertFalse(body["can_submit"])
        self.assertFalse(body["platform_mutated"])
        self.assertEqual("official_submitted", body["workflow_status"])
        self.assertEqual(learning, body.get("learning"))
        self.assertEqual(403, denied.status_code)
        recording.assert_called_once()
        learning_fn.assert_called_once()
        serialized = repr(audit_calls)
        self.assertIn("record_result", serialized)
        self.assertIn("learning_feedback_id", serialized)
        self.assertIn("learning_proposal_id", serialized)
        self.assertNotIn("已提交", serialized)
        self.assertNotIn("内部草稿不进审计", serialized)
        assert_no_private_keys(self, body)

    def test_workbench_capture_learning_is_manager_only_and_never_submits(self):
        captured = {
            "item": {
                "shop_id": "shop-1",
                "resource_type": "after_sales",
                "external_id": "AS-1",
                "workflow_status": "official_submitted",
            },
            "execution_plan": {
                "last_execution": {
                    "step_kind": "learn",
                    "learning": {
                        "proposal_id": 91,
                        "feedback_id": 7,
                        "proposal_only": True,
                        "auto_publish": False,
                    },
                },
                "progress": {"percent": 100},
            },
            "learning": {
                "proposal_id": 91,
                "feedback_id": 7,
                "proposal_only": True,
                "auto_publish": False,
            },
            "already_captured": False,
            "captured": True,
            "event": "learning_captured",
            "platform_mutated": False,
            "can_submit": False,
            "proposal_only": True,
            "auto_publish": False,
        }

        def aftersales_only(_role, permission):
            return permission in {"aftersales.read", "aftersales.manage"}

        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=aftersales_only
        ), patch(
            "server.app.diagnosis_service.capture_work_item_learning", return_value=captured
        ) as capture_fn, patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            ok = self.client.post(
                "/api/commerce/workbench/capture-learning",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-1",
                    "note": "一键沉淀",
                    "force": False,
                },
            )
            denied = self.client.post(
                "/api/commerce/workbench/capture-learning",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "ticket",
                    "external_id": "T-1",
                },
            )
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertFalse(body.get("can_submit"))
        self.assertFalse(body.get("platform_mutated"))
        self.assertFalse(body.get("auto_publish"))
        self.assertTrue(body.get("proposal_only"))
        self.assertEqual(91, (body.get("learning") or {}).get("proposal_id"))
        self.assertEqual(403, denied.status_code)
        capture_fn.assert_called_once()
        serialized = repr(audit_calls)
        self.assertIn("capture_learning", serialized)
        self.assertIn("learning_proposal_id", serialized)
        self.assertNotIn("一键沉淀", serialized)
        assert_no_private_keys(self, body)

    def test_workbench_batch_triage_is_manager_only_and_never_submits(self):
        batch_result = {
            "total": 1,
            "updated": 1,
            "failed": 0,
            "patch_fields": ["assignee", "workflow_status"],
            "platform_mutated": False,
            "can_submit": False,
            "results": [
                {
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-B",
                    "ok": True,
                    "changed_fields": ["assignee", "workflow_status"],
                }
            ],
        }
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.commerce_service.batch_triage_work_items"
        ) as batching_agent:
            denied = self.client.post(
                "/api/commerce/workbench/batch",
                headers=self.headers,
                json={
                    "items": [{"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-B"}],
                    "assignee": "值班",
                },
            )
        self.assertEqual(403, denied.status_code)
        batching_agent.assert_not_called()

        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.commerce_service.batch_triage_work_items", return_value=batch_result
        ) as batching, patch("server.app.audit") as audit_mock:
            ok = self.client.post(
                "/api/commerce/workbench/batch",
                headers=self.headers,
                json={
                    "items": [
                        {"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-B"},
                    ],
                    "assignee": "值班",
                    "workflow_status": "collecting_evidence",
                    "append_internal_note": "批量备注不应进审计正文",
                },
            )
            empty = self.client.post(
                "/api/commerce/workbench/batch",
                headers=self.headers,
                json={"items": [{"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-B"}]},
            )
            blocked_stage = self.client.post(
                "/api/commerce/workbench/batch",
                headers=self.headers,
                json={
                    "items": [{"shop_id": "shop-1", "resource_type": "after_sales", "external_id": "AS-B"}],
                    "workflow_status": "awaiting_official",
                },
            )
        self.assertEqual(400, empty.status_code)
        self.assertIn(blocked_stage.status_code, {400, 422})
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertEqual(1, body["updated"])
        self.assertFalse(body["platform_mutated"])
        self.assertFalse(body["can_submit"])
        batching.assert_called()
        call_kwargs = batching.call_args.kwargs
        patch_arg = call_kwargs.get("patch") if call_kwargs else batching.call_args[1].get("patch")
        if patch_arg is None and batching.call_args[0]:
            # signature (items, *, patch=..., actor=...)
            patch_arg = batching.call_args.kwargs.get("patch")
        self.assertIsNotNone(patch_arg)
        self.assertEqual("值班", patch_arg.get("assignee"))
        self.assertEqual("collecting_evidence", patch_arg.get("workflow_status"))
        audit_mock.assert_called()
        detail = audit_mock.call_args[0][6]
        self.assertIsInstance(detail, dict)
        self.assertEqual(1, detail.get("updated"))
        self.assertNotIn("draft_text", detail)
        self.assertNotIn("批量备注不应进审计正文", str(detail))

    def test_workbench_batch_triage_blocks_unassigned_shop(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.commerce_service.batch_triage_work_items"
        ) as batching:
            response = self.client.post(
                "/api/commerce/workbench/batch",
                headers=self.headers,
                json={
                    "items": [{"shop_id": "shop-2", "resource_type": "after_sales", "external_id": "AS-X"}],
                    "assignee": "x",
                },
            )
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual(0, body["updated"])
        self.assertEqual(1, body["failed"])
        self.assertFalse(body["platform_mutated"])
        if batching.called:
            args = batching.call_args[0]
            self.assertEqual([], args[0])




    def test_workbench_advance_is_internal_only_and_permissioned(self):
        advanced = {
            "item": {
                "id": 1,
                "shop_id": "shop-1",
                "resource_type": "ticket",
                "external_id": "T-1",
                "workflow_status": "draft_ready",
                "execution_plan": {
                    "current_step_id": "review",
                    "progress": {"done": 2, "total": 5, "percent": 40},
                    "steps": [{"id": "verify", "status": "done"}, {"id": "draft", "status": "done"}],
                },
            },
            "execution_plan": {
                "current_step_id": "review",
                "progress": {"done": 2, "total": 5, "percent": 40},
                "steps": [{"id": "verify", "status": "done"}, {"id": "draft", "status": "done"}],
            },
            "event": "manual_advance",
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
        }

        def ticket_only(_role, permission):
            return permission in {"ticket.read", "ticket.manage"}

        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch(
            "server.app.diagnosis_service.advance_work_item_execution", return_value=advanced
        ) as advancing, patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            ok = self.client.post(
                "/api/commerce/workbench/advance",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "ticket",
                    "external_id": "T-1",
                    "step_id": "draft",
                    "note": "推进内部步骤",
                },
            )
            denied = self.client.post(
                "/api/commerce/workbench/advance",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-1",
                    "step_id": "draft",
                },
            )
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertFalse(body.get("can_submit"))
        self.assertFalse(body.get("platform_mutated"))
        self.assertEqual("manual_advance", body.get("event"))
        self.assertEqual(40, ((body.get("execution_plan") or {}).get("progress") or {}).get("percent"))
        self.assertEqual(403, denied.status_code)
        advancing.assert_called_once()
        serialized = repr(audit_calls).lower()
        self.assertIn("advance_execution", serialized)
        self.assertNotIn("推进内部步骤", serialized)  # note body may be omitted; ensure no draft body
        self.assertNotIn("draft_text", serialized)

    def test_workbench_advance_until_human_is_permissioned_and_audited(self):
        pipeline = {
            "item": {"external_id": "T-PIPE-1", "workflow_status": "draft_ready"},
            "execution_plan": {
                "current_step_id": "review",
                "progress": {"percent": 50},
                "last_pipeline": {
                    "mode": "until_human",
                    "stop_reason": "waiting_human",
                    "platform_mutated": False,
                    "can_submit": False,
                },
            },
            "event": "run_until_human",
            "mode": "until_human",
            "steps_executed": [
                {
                    "step_id": "verify",
                    "step_kind": "verify",
                    "executed": True,
                    "outcome_note": "已核验举证",
                    "platform_mutated": False,
                    "can_submit": False,
                },
                {
                    "step_id": "draft",
                    "step_kind": "draft",
                    "executed": True,
                    "draft_updated": True,
                    "outcome_note": "已生成草稿",
                    "platform_mutated": False,
                    "can_submit": False,
                },
            ],
            "step_count": 2,
            "stop_reason": "waiting_human",
            "stop_step": {
                "step_id": "review",
                "step_kind": "review",
                "step_title": "人工审核",
                "owner": "human",
            },
            "outcome_note": "已内部执行：verify → draft；已停在人工门禁「人工审核」",
            "plan_created": True,
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
            "step_execution": {
                "step_id": "draft",
                "step_kind": "draft",
                "executed": True,
                "outcome_note": "已生成草稿",
            },
        }

        def ticket_only(_role, permission):
            return permission in {"ticket.read", "ticket.manage"}

        audit_calls = []
        with patch("server.app.admin_repository.user_by_token", return_value=self.manager), patch(
            "server.app.has_permission", side_effect=ticket_only
        ), patch(
            "server.app.diagnosis_service.run_work_item_execution_until_human",
            return_value=pipeline,
        ) as running, patch(
            "server.app.audit", side_effect=lambda *args, **kwargs: audit_calls.append((args, kwargs))
        ):
            ok = self.client.post(
                "/api/commerce/workbench/advance",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "ticket",
                    "external_id": "T-PIPE-1",
                    "mode": "until_human",
                    "ensure_plan": True,
                    "max_steps": 5,
                    "note": "内部执行到人工门禁",
                },
            )
            denied = self.client.post(
                "/api/commerce/workbench/advance",
                headers=self.headers,
                json={
                    "shop_id": "shop-1",
                    "resource_type": "after_sales",
                    "external_id": "AS-PIPE-1",
                    "mode": "until_human",
                },
            )
        self.assertEqual(200, ok.status_code, ok.text)
        body = ok.json()
        self.assertEqual("until_human", body.get("mode"))
        self.assertEqual("run_until_human", body.get("event"))
        self.assertEqual(2, body.get("step_count"))
        self.assertEqual("waiting_human", body.get("stop_reason"))
        self.assertFalse(body.get("can_submit"))
        self.assertFalse(body.get("platform_mutated"))
        self.assertEqual(403, denied.status_code)
        running.assert_called_once()
        call_kwargs = running.call_args.kwargs
        self.assertEqual(True, call_kwargs.get("ensure_plan"))
        self.assertEqual(5, call_kwargs.get("max_steps"))
        serialized = repr(audit_calls).lower()
        self.assertIn("advance_execution", serialized)
        self.assertIn("until_human", serialized)
        self.assertIn("waiting_human", serialized)
        self.assertNotIn("内部执行到人工门禁", serialized)
        self.assertNotIn("draft_text", serialized)
        self.assertNotIn("已生成草稿", serialized)






if __name__ == "__main__":
    unittest.main()
