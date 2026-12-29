"""API tests for classic DSR list/sync endpoints."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from server.app import app


class DsrAPITests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.headers = {"Authorization": "Bearer test-token"}
        self.owner = {
            "id": 1,
            "username": "owner",
            "role": "owner",
            "shop_ids": [],
            "active": True,
        }
        self.agent = {
            "id": 2,
            "username": "agent",
            "role": "agent",
            "shop_ids": ["shop-1"],
            "active": True,
        }

    def test_list_dsr_returns_pending_when_empty(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.operations_service.latest_dsr", return_value=[]
        ):
            response = self.client.get("/api/dsr", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual([], body["items"])
        self.assertEqual("pending", body["source"])

    def test_list_dsr_returns_connected_when_snapshot_exists(self):
        rows = [{
            "shop_id": "shop-1",
            "description": 4.8,
            "logistics": 4.7,
            "service": 4.9,
            "overall_star": 4.6,
            "growth_level": "L4",
            "evaluation_rank": "前20%",
            "goods_health_score": 88.5,
            "service_experience_score": 4.7,
            "inquiry_conversion_rate": 32.5,
            "official_three_min_rate": 92.0,
            "extra_metrics": {"miscscore": 1.0},
            "source": "pdd_mms_browser",
            "captured_at": "2026-07-15T10:00:00",
        }]
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.operations_service.latest_dsr", return_value=rows
        ):
            response = self.client.get("/api/dsr", headers=self.headers)
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual(1, len(body["items"]))
        self.assertEqual("connected", body["source"])
        item = body["items"][0]
        self.assertEqual(4.6, item["overall_star"])
        self.assertEqual("L4", item["growth_level"])
        self.assertEqual("前20%", item["evaluation_rank"])
        self.assertEqual(88.5, item["goods_health_score"])
        self.assertEqual(4.7, item["service_experience_score"])
        self.assertEqual(32.5, item["inquiry_conversion_rate"])
        self.assertEqual(92.0, item["official_three_min_rate"])
        self.assertEqual({"miscscore": 1.0}, item["extra_metrics"])

    def test_agent_cannot_sync_dsr(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.agent), patch(
            "server.app.operations_service.sync_shop_dsr"
        ) as sync:
            response = self.client.post(
                "/api/dsr/sync", headers=self.headers, json={"shop_id": "shop-1"}
            )
        self.assertEqual(403, response.status_code)
        sync.assert_not_called()

    def test_owner_sync_all_uses_service(self):
        result = {
            "total": 1,
            "ok": 1,
            "failed": 0,
            "items": [{"shop_id": "shop-1", "status": "ok"}],
        }
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.operations_service.sync_all_dsr", return_value=result
        ) as sync_all, patch("server.app.audit"), patch(
            "server.app.config.get", side_effect=lambda key, default=None: {
                "dsr.prefer_browser": True,
            }.get(key, default)
        ):
            response = self.client.post(
                "/api/dsr/sync", headers=self.headers, json={"shop_id": "all"}
            )
        self.assertEqual(200, response.status_code, response.text)
        body = response.json()
        self.assertEqual(1, body["ok"])
        sync_all.assert_called_once()

    def test_owner_sync_one_shop_records_failure_as_502(self):
        with patch("server.app.admin_repository.user_by_token", return_value=self.owner), patch(
            "server.app.operations_service.sync_shop_dsr", side_effect=RuntimeError("login expired")
        ), patch("server.app.operations_service.create_alert") as alert, patch(
            "server.app.audit"
        ), patch(
            "server.app.config.get", side_effect=lambda key, default=None: {
                "dsr.prefer_browser": True,
            }.get(key, default)
        ):
            response = self.client.post(
                "/api/dsr/sync", headers=self.headers, json={"shop_id": "shop-1"}
            )
        self.assertEqual(502, response.status_code)
        alert.assert_called()


if __name__ == "__main__":
    unittest.main()
