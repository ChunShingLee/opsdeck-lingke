import unittest
from datetime import datetime
from unittest.mock import patch

from server.app import (
    maybe_run_scheduled_diagnosis,
    settings,
    system_status,
    update_settings,
    SettingsPatch,
)


class SettingsStatusTests(unittest.TestCase):
    def setUp(self):
        self.user = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}
        self.obsidian = {
            "enabled": True,
            "vault_path": "/tmp/test-vault",
            "root": "PDD客服",
        }

    @staticmethod
    def _config_get(key, default=None):
        values = {
            "llm.api_key": "   \n",
            "llm.model_name": "gpt-test",
            "llm.api_base": "",
            "automation.auto_start_all": False,
            "automation.auto_diagnosis_enabled": True,
            "automation.auto_diagnosis_time": "08:30",
            "reports.enabled": True,
            "reports.daily_time": "09:00",
            "agent.hermes_endpoint": "http://127.0.0.1:8642/v1",
            "agent.hermes_model": "hermes-agent",
            "agent.hermes_api_key": "super-secret-hermes-key",
            "agent.ops_enhance": False,
            "agent.backend": "builtin",
            "learning.enabled": True,
            "dsr.enabled": True,
            "dsr.sync_interval_hours": 6,
            "prompt.role_prompt": "",
            "prompt.tone": "",
            "prompt.response_style": "",
            "prompt.language_policy": "",
            "prompt.few_shot_examples": [],
            "prompt.instructions": [],
            "prompt.forbidden_topics": [],
            "prompt.handoff_rules": [],
            "vision.enabled": True,
            "vision.model_name": "qwen-vl-plus",
            "vision.api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "vision.api_key": "   \n",
            "vision.timeout_seconds": 25,
            "vision.download_timeout_seconds": 15,
            "vision.max_bytes": 8388608,
            "vision.classify_prompt": "",
        }
        return values.get(key, default)

    def test_whitespace_only_api_key_is_not_reported_as_configured(self):
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ):
            result = settings(self.user)

        self.assertFalse(result["llm"]["api_key_configured"])

    def test_system_status_and_settings_use_the_same_key_semantics(self):
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ), patch("server.app.runtime_manager.readiness", return_value={"ready": False, "issues": ["LLM API Key 未配置"]}), patch(
            "server.app.operations_service.latest_dsr", return_value=[]
        ):
            status = system_status(self.user)
            configured = settings(self.user)["llm"]["api_key_configured"]

        self.assertFalse(status["llm_configured"])
        self.assertFalse(configured)
        self.assertFalse(status["auto_start_all"])
        self.assertTrue(status["auto_diagnosis_enabled"])
        self.assertEqual(status["auto_diagnosis_time"], "08:30")

    def test_settings_exposes_auto_diagnosis_automation_keys(self):
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ):
            result = settings(self.user)

        self.assertIn("automation", result)
        self.assertTrue(result["automation"]["auto_diagnosis_enabled"])
        self.assertEqual(result["automation"]["auto_diagnosis_time"], "08:30")

    def test_settings_never_returns_hermes_api_key(self):
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ):
            result = settings(self.user)

        self.assertTrue(result["agent"]["hermes_api_key_configured"])
        self.assertNotIn("hermes_api_key", result["agent"])
        self.assertNotIn("super-secret-hermes-key", repr(result))

    def test_update_settings_rejects_invalid_auto_diagnosis_time(self):
        from fastapi import HTTPException

        body = SettingsPatch(auto_diagnosis_time="25:99")
        with patch("server.app.config.get", side_effect=self._config_get), patch(
            "server.app.config.set"
        ) as set_mock:
            with self.assertRaises(HTTPException) as ctx:
                update_settings(body, request=None, user=self.user)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("自动诊断时间", str(ctx.exception.detail))
        set_mock.assert_not_called()



    def test_system_status_includes_multi_shop_ops_policy(self):
        accounts = [
            {"shop_id": "s1", "user_id": "u1", "username": "a1", "cookies": {"k": "v"}, "credentials_available": True},
            {"shop_id": "s2", "user_id": "u2", "username": "a2", "cookies": {}, "credentials_available": False},
        ]
        manager = {"id": 2, "username": "mgr", "role": "manager", "shop_ids": ["s1"]}
        fake_db = type("FakeDB", (), {"get_all_accounts_with_details": staticmethod(lambda: accounts)})()
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ), patch("server.app.runtime_manager.readiness", return_value={"ready": True, "issues": []}), patch(
            "server.app.operations_service.latest_dsr", return_value=[]
        ), patch("server.app.db_manager", fake_db), patch(
            "server.app.runtime_manager.status", return_value=[
                {"shop_id": "s1", "user_id": "u1", "state": "running"},
            ]
        ):
            owner_status = system_status(self.user)
            manager_status = system_status(manager)

        owner_ms = owner_status["multi_shop"]
        self.assertEqual(owner_ms["scope_mode"], "all")
        self.assertEqual(owner_ms["visible_shop_count"], 2)
        self.assertEqual(owner_ms["account_count"], 2)
        self.assertEqual(owner_ms["running_accounts"], 1)
        self.assertTrue(owner_ms["policy"]["start_all_respects_shop_scope"])
        self.assertFalse(owner_ms["auto_start_all"])
        self.assertTrue(owner_ms["auto_diagnosis_enabled"])

        manager_ms = manager_status["multi_shop"]
        self.assertEqual(manager_ms["scope_mode"], "assigned")
        self.assertEqual(manager_ms["authorized_shop_count"], 1)
        self.assertEqual(manager_ms["visible_shop_count"], 1)
        self.assertEqual(manager_ms["account_count"], 1)
        self.assertEqual(manager_ms["assigned_shop_ids"], ["s1"])
        self.assertEqual(manager_ms["running_accounts"], 1)



    def test_system_status_includes_data_sync_transparency(self):
        dsr_rows = [{
            "shop_id": "s1",
            "description": 4.8,
            "logistics": 4.7,
            "service": 4.9,
            "overall_star": 4.8,
            "growth_level": "L3",
            "evaluation_rank": "前20%",
            "goods_health_score": 90,
            "service_experience_score": 88,
            "inquiry_conversion_rate": 12.5,
            "official_three_min_rate": 96.0,
            "source": "browser",
            "captured_at": "2026-07-15T10:00:00",
        }]
        commerce_sync = {
            "orders": {"status": "success", "finished_at": "2026-07-15T09:00:00", "started_at": "2026-07-15T08:59:00", "error": None, "shop_id": "s1", "fetched": 10, "stored": 10},
            "after_sales": {"status": "failed", "finished_at": "2026-07-15T09:05:00", "started_at": "2026-07-15T09:04:00", "error": "cookie expired", "shop_id": "s1", "fetched": 0, "stored": 0},
            "tickets": {"status": "never", "finished_at": None, "started_at": None, "error": None, "shop_id": None, "fetched": 0, "stored": 0},
            "appeals": {"status": "never", "finished_at": None, "started_at": None, "error": None, "shop_id": None, "fetched": 0, "stored": 0},
        }
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ), patch("server.app.runtime_manager.readiness", return_value={"ready": True, "issues": []}), patch(
            "server.app.operations_service.latest_dsr", return_value=dsr_rows
        ), patch(
            "server.app.operations_service.quality_completeness", return_value={
                "connected_shops": 1, "partial_shops": 0, "full_shops": 1, "snapshot_count": 1,
                "last_captured_at": "2026-07-15T10:00:00", "source": "connected",
            }
        ), patch(
            "server.app.commerce_service.latest_sync_overview", return_value=commerce_sync
        ), patch("server.app.db_manager", type("FakeDB", (), {"get_all_accounts_with_details": staticmethod(lambda: [])})()), patch(
            "server.app.runtime_manager.status", return_value=[]
        ):
            status = system_status(self.user)

        self.assertEqual("connected", status["dsr_source"])
        self.assertIn("data_sync", status)
        self.assertEqual("connected", status["data_sync"]["dsr"]["status"])
        self.assertEqual("success", status["data_sync"]["commerce"]["orders"]["status"])
        self.assertEqual("failed", status["data_sync"]["commerce"]["after_sales"]["status"])
        self.assertEqual("cookie expired", status["data_sync"]["commerce"]["after_sales"]["error"])
        self.assertEqual(1, status["quality_completeness"]["full_shops"])


    def test_settings_exposes_public_notifications(self):
        def config_get(key, default=None):
            values = {
                "llm.api_key": "k",
                "llm.model_name": "gpt-test",
                "llm.api_base": "",
                "automation.auto_start_all": False,
                "automation.auto_diagnosis_enabled": True,
                "automation.auto_diagnosis_time": "08:30",
                "reports.enabled": True,
                "reports.daily_time": "09:00",
                "agent.hermes_endpoint": "http://127.0.0.1:8642/v1",
                "agent.hermes_model": "hermes-agent",
                "agent.hermes_api_key": "",
                "agent.ops_enhance": False,
                "agent.backend": "builtin",
                "learning.enabled": True,
                "prompt.role_prompt": "",
                "prompt.tone": "",
                "prompt.response_style": "",
                "prompt.language_policy": "",
                "prompt.few_shot_examples": [],
                "prompt.instructions": [],
                "prompt.forbidden_topics": [],
                "prompt.handoff_rules": [],
                "notifications.feishu_enabled": True,
                "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                "notifications.feishu_secret": "secret-value",
                "notifications.notify_daily_report": True,
                "notifications.notify_alerts": True,
                "notifications.alert_min_severity": "warning",
            }
            return values.get(key, default)

        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=config_get
        ):
            result = settings(self.user)

        notifications = result["notifications"]
        self.assertTrue(notifications["feishu_enabled"])
        self.assertTrue(notifications["ready"])
        self.assertNotIn("feishu_webhook_url", notifications)
        self.assertNotIn("feishu_secret", notifications)
        self.assertNotIn("secret-value", repr(result))

    def test_settings_exposes_vision_block_without_plaintext_key(self):
        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ):
            result = settings(self.user)

        vision = result["vision"]
        self.assertTrue(vision["enabled"])
        self.assertEqual(vision["model_name"], "qwen-vl-plus")
        self.assertEqual(vision["max_bytes"], 8388608)
        # 空白 api_key 视为未配置，且读取接口不回传明文
        self.assertFalse(vision["api_key_configured"])
        self.assertNotIn("api_key", vision)

    def test_update_settings_persists_vision_and_resets_vision_client(self):
        from fastapi import HTTPException  # noqa: F401

        # 可变的 config mock：config.set 写入后，后续 config.get 能读回，模拟真实配置存储
        store: dict = {}

        def config_get(key, default=None):
            if key in store:
                return store[key]
            return self._config_get(key, default)

        def config_set(key, value, save=False):
            store[key] = value

        body = SettingsPatch(
            obsidian_vault_path="/tmp/test-vault",
            vision_enabled=True,
            vision_model_name="qwen-vl-plus",
            vision_api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
            vision_api_key="sk-vision-123",
            vision_timeout_seconds=60,
            vision_download_timeout_seconds=20,
            vision_max_bytes=16777216,
            vision_classify_prompt="你是图片分类器",
        )
        with patch("server.app.config.get", side_effect=config_get), patch(
            "server.app.config.set", side_effect=config_set
        ) as set_mock, patch("server.app.config.save"), patch(
            "server.app.load_obsidian_config", return_value=self.obsidian
        ), patch("server.app.configured_obsidian_bridge"), patch("server.app.audit"), patch(
            "Message.handlers.vision_handler.vision_handler"
        ) as vision_mock:
            result = update_settings(body, request=None, user=self.user)

        written = {c.args[0]: c.args[1] for c in set_mock.call_args_list}
        self.assertEqual(written["vision.api_base"], "https://dashscope.aliyuncs.com/compatible-mode/v1")
        self.assertEqual(written["vision.api_key"], "sk-vision-123")
        self.assertEqual(written["vision.timeout_seconds"], 60)
        self.assertEqual(written["vision.max_bytes"], 16777216)
        vision_mock.reset_client.assert_called_once()
        self.assertEqual(result["vision"]["model_name"], "qwen-vl-plus")
        self.assertTrue(result["vision"]["api_key_configured"])
        self.assertNotIn("api_key", result["vision"])

    def test_update_settings_rejects_invalid_vision_api_base(self):
        from fastapi import HTTPException

        body = SettingsPatch(
            obsidian_vault_path="/tmp/test-vault",
            vision_api_base="not-a-url",
        )
        with patch("server.app.config.get", side_effect=self._config_get), patch(
            "server.app.config.set"
        ) as set_mock:
            with self.assertRaises(HTTPException) as ctx:
                update_settings(body, request=None, user=self.user)
        self.assertEqual(ctx.exception.status_code, 400)
        set_mock.assert_not_called()

    def test_update_settings_rejects_invalid_vision_numeric_limits(self):
        from fastapi import HTTPException

        bodies = (
            SettingsPatch(obsidian_vault_path="/tmp/test-vault", vision_timeout_seconds=999),
            SettingsPatch(obsidian_vault_path="/tmp/test-vault", vision_download_timeout_seconds=0),
            SettingsPatch(obsidian_vault_path="/tmp/test-vault", vision_max_bytes=100),
            SettingsPatch(obsidian_vault_path="/tmp/test-vault", vision_max_bytes=60 * 1024 * 1024),
        )
        for patch_body in bodies:
            with self.subTest(body=patch_body), patch(
                "server.app.config.get", side_effect=self._config_get
            ), patch("server.app.config.set") as set_mock:
                with self.assertRaises(HTTPException) as ctx:
                    update_settings(patch_body, request=None, user=self.user)
            self.assertEqual(ctx.exception.status_code, 400)
            set_mock.assert_not_called()

    def test_update_settings_blank_vision_key_keeps_existing(self):
        with patch("server.app.config.get", side_effect=self._config_get), patch(
            "server.app.config.set"
        ) as set_mock, patch("server.app.config.save"), patch(
            "server.app.load_obsidian_config", return_value=self.obsidian
        ), patch("server.app.configured_obsidian_bridge"), patch("server.app.audit"), patch(
            "Message.handlers.vision_handler.vision_handler"
        ):
            update_settings(
                SettingsPatch(obsidian_vault_path="/tmp/test-vault", vision_api_key=""),
                request=None,
                user=self.user,
            )

        written = {c.args[0]: c.args[1] for c in set_mock.call_args_list}
        self.assertNotIn("vision.api_key", written)

    def test_update_settings_redacts_vision_api_key_in_audit(self):
        with patch("server.app.config.get", side_effect=self._config_get), patch(
            "server.app.config.set"
        ), patch("server.app.config.save"), patch(
            "server.app.load_obsidian_config", return_value=self.obsidian
        ), patch("server.app.configured_obsidian_bridge"), patch(
            "server.app.audit"
        ) as audit_mock, patch("Message.handlers.vision_handler.vision_handler"):
            update_settings(
                SettingsPatch(
                    obsidian_vault_path="/tmp/test-vault",
                    vision_api_key="sk-vision-top-secret",
                ),
                request=None,
                user=self.user,
            )

        self.assertEqual(audit_mock.call_count, 1)
        detail = audit_mock.call_args.kwargs.get("detail") or audit_mock.call_args[1]["detail"]
        self.assertEqual(detail["vision_api_key"], "[REDACTED]")
        self.assertNotIn("sk-vision-top-secret", repr(detail))




class ScheduledDiagnosisTests(unittest.TestCase):
    def test_skips_when_disabled(self):
        status = maybe_run_scheduled_diagnosis(
            now=datetime(2026, 7, 15, 9, 0),
            last_diagnosis_date=None,
            enabled=False,
            run_diagnose=False,
        )
        self.assertFalse(status["ran"])
        self.assertEqual(status["skipped"], "disabled")

    def test_skips_before_schedule(self):
        status = maybe_run_scheduled_diagnosis(
            now=datetime(2026, 7, 15, 7, 0),
            last_diagnosis_date=None,
            enabled=True,
            target_time="08:30",
            run_diagnose=False,
        )
        self.assertFalse(status["ran"])
        self.assertEqual(status["skipped"], "before_schedule")

    def test_skips_when_already_ran_today(self):
        status = maybe_run_scheduled_diagnosis(
            now=datetime(2026, 7, 15, 10, 0),
            last_diagnosis_date="2026-07-15",
            enabled=True,
            target_time="08:30",
            run_diagnose=False,
        )
        self.assertFalse(status["ran"])
        self.assertEqual(status["skipped"], "already_ran_today")

    def test_runs_and_creates_warning_alert_for_urgent_findings(self):
        diagnose_result = {
            "summary": "测试摘要",
            "findings": [
                {"code": "reply_failures", "priority": "high"},
                {"code": "healthy", "priority": "low"},
            ],
            "actions_created_count": 2,
            "proposals_created_count": 1,
        }
        with patch(
            "server.app.diagnosis_service.diagnose_shop", return_value=diagnose_result
        ) as diagnose_mock, patch(
            "server.app.operations_service.create_alert", return_value={"id": 9}
        ) as alert_mock:
            status = maybe_run_scheduled_diagnosis(
                now=datetime(2026, 7, 15, 8, 30),
                last_diagnosis_date=None,
                enabled=True,
                target_time="08:30",
            )

        self.assertTrue(status["ran"])
        self.assertEqual(status["last_diagnosis_date"], "2026-07-15")
        self.assertEqual(status["urgent_count"], 1)
        self.assertEqual(status["proposals_created_count"], 1)
        diagnose_mock.assert_called_once()
        kwargs = diagnose_mock.call_args.kwargs
        self.assertEqual(kwargs["actor"], "scheduler")
        self.assertTrue(kwargs["create_actions"])
        alert_mock.assert_called_once()
        self.assertEqual(alert_mock.call_args.args[0], "diagnosis")
        self.assertEqual(alert_mock.call_args.kwargs.get("severity") or alert_mock.call_args[1].get("severity"), "warning")

    def test_runs_info_alert_for_non_urgent_actionable(self):
        diagnose_result = {
            "summary": "一般问题",
            "findings": [{"code": "slow_reply", "priority": "medium"}],
            "actions_created_count": 1,
            "proposals_created_count": 0,
        }
        with patch(
            "server.app.diagnosis_service.diagnose_shop", return_value=diagnose_result
        ), patch(
            "server.app.operations_service.create_alert", return_value={"id": 3}
        ) as alert_mock:
            status = maybe_run_scheduled_diagnosis(
                now=datetime(2026, 7, 15, 9, 0),
                last_diagnosis_date="2026-07-14",
                enabled=True,
                target_time="08:30",
            )
        self.assertTrue(status["ran"])
        self.assertEqual(status["urgent_count"], 0)
        self.assertEqual(status["actionable_count"], 1)
        self.assertEqual(alert_mock.call_args.kwargs.get("severity") or alert_mock.call_args[1].get("severity"), "info")

    def test_invalid_target_time_falls_back_to_default_schedule(self):
        with patch(
            "server.app.diagnosis_service.diagnose_shop",
            return_value={"findings": [], "actions_created_count": 0, "proposals_created_count": 0},
        ) as diagnose_mock, patch("server.app.operations_service.create_alert"):
            before = maybe_run_scheduled_diagnosis(
                now=datetime(2026, 7, 15, 8, 0),
                last_diagnosis_date=None,
                enabled=True,
                target_time="bad",
            )
            after = maybe_run_scheduled_diagnosis(
                now=datetime(2026, 7, 15, 8, 30),
                last_diagnosis_date=None,
                enabled=True,
                target_time="bad",
            )
        self.assertEqual(before["skipped"], "before_schedule")
        self.assertTrue(after["ran"])
        diagnose_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
