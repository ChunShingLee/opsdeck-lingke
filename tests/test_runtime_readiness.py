import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

from core.runtime_manager import RuntimeManager, RuntimeReadinessError
from server.app import RuntimeBody, runtime_start


class RuntimeReadinessTests(unittest.TestCase):
    def setUp(self):
        self.manager = RuntimeManager()
        self.account = {
            "shop_id": "shop-1",
            "user_id": "account-1",
            "username": "operator",
            "cookies": json.dumps({"session": "present"}),
        }
        self.temp = tempfile.TemporaryDirectory()
        self.vault = Path(self.temp.name)
        (self.vault / "PDD客服").mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def _config_get(self, key, default=None):
        values = {
            "llm.api_key": "",
            "llm.model_name": "",
            "obsidian.enabled": True,
            "obsidian.vault_path": str(self.vault),
            "obsidian.root": "PDD客服",
        }
        return values.get(key, default)

    def test_start_is_blocked_before_channel_or_thread_creation(self):
        fake_db = SimpleNamespace(get_account=lambda *_: self.account)
        with patch("core.runtime_manager.config.get", side_effect=self._config_get), patch(
            "core.runtime_manager.db_manager", fake_db
        ), patch("core.runtime_manager.operations_service.create_alert") as create_alert, patch(
            "core.runtime_manager.PDDChannel"
        ) as channel_class:
            with self.assertRaises(RuntimeReadinessError) as raised:
                self.manager.start("shop-1", "account-1")

        self.assertIn("LLM API Key 未配置", raised.exception.issues)
        self.assertIn("LLM 模型名称未配置", raised.exception.issues)
        channel_class.assert_not_called()
        handle = self.manager._handles["shop-1:account-1"]
        self.assertEqual("error", handle.state)
        self.assertIsNone(handle.thread)
        create_alert.assert_called_once()

    def test_start_all_returns_complete_error_items(self):
        fake_db = SimpleNamespace(
            get_all_accounts_with_details=lambda: [self.account],
            get_account=lambda *_: self.account,
        )
        with patch("core.runtime_manager.config.get", side_effect=self._config_get), patch(
            "core.runtime_manager.db_manager", fake_db
        ), patch("core.runtime_manager.operations_service.create_alert"):
            items = self.manager.start_all()

        self.assertEqual(1, len(items))
        item = items[0]
        self.assertEqual("shop-1:account-1", item["key"])
        self.assertEqual("shop-1", item["shop_id"])
        self.assertEqual("account-1", item["user_id"])
        self.assertEqual("error", item["state"])
        self.assertIsInstance(item["error"], str)
        self.assertIsInstance(item["started_at"], str)
        self.assertEqual(
            {"key", "shop_id", "user_id", "username", "state", "error", "started_at"},
            set(item),
        )

    def test_runtime_start_endpoint_maps_readiness_to_http_409(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/runtime/start", "headers": []})
        user = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}

        with patch("server.app.allowed_shops"), patch(
            "server.app.runtime_manager.start",
            side_effect=RuntimeReadinessError(["LLM API Key 未配置"]),
        ), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as raised:
                runtime_start(RuntimeBody(shop_id="shop-1", user_id="account-1"), request, user)

        self.assertEqual(409, raised.exception.status_code)
        self.assertIn("自动回复尚未就绪", raised.exception.detail)

    def test_runtime_handle_does_not_stay_running_after_channel_task_ends(self):
        fake_db = SimpleNamespace(get_account=lambda *_: self.account)

        class FakeChannel:
            async def start_account(self, *_, **__):
                return "session_ended"

        with patch("core.runtime_manager.config.get", side_effect=lambda key, default=None: {
            "llm.api_key": "k",
            "llm.model_name": "m",
            "obsidian.enabled": True,
            "obsidian.vault_path": str(self.vault),
            "obsidian.root": "PDD客服",
        }.get(key, default)), patch(
            "core.runtime_manager.db_manager", fake_db
        ), patch("core.runtime_manager.PDDChannel", return_value=FakeChannel()):
            item = self.manager.start("shop-1", "account-1")
            self.assertEqual("starting", item["state"])
            for _ in range(50):
                state = self.manager.status()[0]["state"]
                if state == "error":
                    break
                time.sleep(0.02)

        item = self.manager.status()[0]
        self.assertEqual("error", item["state"])
        self.assertEqual("session_ended", item["error"])


if __name__ == "__main__":
    unittest.main()
