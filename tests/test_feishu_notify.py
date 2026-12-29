import base64
import hashlib
import hmac
import json
import unittest
from unittest.mock import MagicMock, patch

from utils.feishu_notify import (
    format_alert_text,
    maybe_notify_alert,
    maybe_notify_daily_report,
    public_notification_settings,
    send_test_message,
    severity_meets_threshold,
    validate_feishu_webhook_url,
)


class _FakeConfig:
    def __init__(self, values=None):
        self.values = {
            "notifications.feishu_enabled": False,
            "notifications.feishu_webhook_url": "",
            "notifications.feishu_secret": "",
            "notifications.notify_daily_report": True,
            "notifications.notify_alerts": True,
            "notifications.alert_min_severity": "warning",
        }
        if values:
            self.values.update(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


class FeishuNotifyTests(unittest.TestCase):
    def test_validate_accepts_official_https_hook(self):
        url = "https://open.feishu.cn/open-apis/bot/v2/hook/abc-123"
        self.assertEqual(validate_feishu_webhook_url(url), url)

    def test_validate_rejects_http_and_non_feishu_hosts(self):
        with self.assertRaises(ValueError):
            validate_feishu_webhook_url("http://open.feishu.cn/open-apis/bot/v2/hook/x")
        with self.assertRaises(ValueError):
            validate_feishu_webhook_url("https://evil.example/open-apis/bot/v2/hook/x")
        with self.assertRaises(ValueError):
            validate_feishu_webhook_url("https://open.feishu.cn/not-a-hook")
        with self.assertRaises(ValueError):
            validate_feishu_webhook_url("https://user:pass@open.feishu.cn/open-apis/bot/v2/hook/x")

    def test_severity_threshold(self):
        self.assertTrue(severity_meets_threshold("warning", "warning"))
        self.assertTrue(severity_meets_threshold("critical", "warning"))
        self.assertFalse(severity_meets_threshold("info", "warning"))
        self.assertTrue(severity_meets_threshold("INFO", "info"))

    def test_public_settings_never_leak_secrets(self):
        cfg = _FakeConfig(
            {
                "notifications.feishu_enabled": True,
                "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/secret-token",
                "notifications.feishu_secret": "super-secret",
            }
        )
        public = public_notification_settings(cfg)
        self.assertTrue(public["ready"])
        self.assertTrue(public["feishu_webhook_configured"])
        self.assertTrue(public["feishu_secret_configured"])
        blob = repr(public)
        self.assertNotIn("super-secret", blob)
        self.assertNotIn("secret-token", blob)
        self.assertNotIn("feishu_webhook_url", public)
        self.assertNotIn("feishu_secret", public)

    def test_maybe_notify_alert_skips_when_disabled_or_below_threshold(self):
        disabled = _FakeConfig({"notifications.feishu_enabled": False})
        self.assertEqual(
            maybe_notify_alert(disabled, title="t", severity="critical")["reason"],
            "disabled",
        )
        ready = _FakeConfig(
            {
                "notifications.feishu_enabled": True,
                "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/x",
                "notifications.alert_min_severity": "error",
            }
        )
        self.assertEqual(
            maybe_notify_alert(ready, title="t", severity="warning")["reason"],
            "below_threshold",
        )

    def test_maybe_notify_daily_report_skips_when_toggle_off(self):
        cfg = _FakeConfig(
            {
                "notifications.feishu_enabled": True,
                "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/x",
                "notifications.notify_daily_report": False,
            }
        )
        result = maybe_notify_daily_report(cfg, {"title": "日报", "content": "摘要"})
        self.assertTrue(result.get("skipped"))
        self.assertEqual(result.get("reason"), "disabled")

    def test_send_test_message_posts_signed_payload(self):
        cfg = _FakeConfig(
            {
                "notifications.feishu_enabled": True,
                "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                "notifications.feishu_secret": "sign-me",
            }
        )
        captured = {}

        class _Resp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"code": 0, "msg": "ok"}).encode("utf-8")

        def fake_urlopen(request, timeout=8.0):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _Resp()

        with patch("utils.feishu_notify.urlopen", side_effect=fake_urlopen):
            result = send_test_message(cfg)

        self.assertTrue(result["ok"])
        self.assertEqual(captured["url"], "https://open.feishu.cn/open-apis/bot/v2/hook/abc")
        body = captured["body"]
        self.assertEqual(body["msg_type"], "text")
        self.assertIn("测试通知", body["content"]["text"])
        self.assertIn("timestamp", body)
        self.assertIn("sign", body)
        string_to_sign = f"{body['timestamp']}\nsign-me"
        expected = base64.b64encode(
            hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        ).decode("utf-8")
        self.assertEqual(body["sign"], expected)

    def test_alert_text_mentions_no_auto_platform_submit(self):
        text = format_alert_text(
            title="诊断有高优问题",
            detail="reply_failures",
            severity="warning",
            alert_type="diagnosis",
            shop_id="s1",
        )
        self.assertIn("不会自动提交平台售后", text)
        self.assertIn("s1", text)


class SettingsNotificationsAPITests(unittest.TestCase):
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
            "llm.api_key": "k",
            "llm.model_name": "gpt-test",
            "llm.api_base": "https://api.example",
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
            "notifications.feishu_enabled": True,
            "notifications.feishu_webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/token-xyz",
            "notifications.feishu_secret": "feishu-secret-value",
            "notifications.notify_daily_report": True,
            "notifications.notify_alerts": True,
            "notifications.alert_min_severity": "warning",
        }
        return values.get(key, default)

    def test_settings_and_status_expose_public_notifications_only(self):
        from server.app import settings, system_status

        with patch("server.app.load_obsidian_config", return_value=self.obsidian), patch(
            "server.app.config.get", side_effect=self._config_get
        ), patch(
            "server.app.runtime_manager.readiness",
            return_value={"ready": True, "issues": []},
        ), patch(
            "server.app.operations_service.latest_dsr", return_value=[]
        ), patch(
            "server.app.operations_service.quality_completeness",
            return_value={"state": "pending"},
        ), patch(
            "server.app.commerce_service.latest_sync_overview",
            return_value={"state": "pending"},
        ), patch(
            "server.app.build_multi_shop_ops_policy",
            return_value={"feishu_notify_ready": True},
        ):
            settings_payload = settings(self.user)
            status_payload = system_status(self.user)

        for label, payload in (
            ("settings", settings_payload["notifications"]),
            ("status", status_payload["notifications"]),
        ):
            with self.subTest(label=label):
                self.assertTrue(payload["feishu_enabled"])
                self.assertTrue(payload["ready"])
                self.assertTrue(payload["feishu_webhook_configured"])
                self.assertNotIn("feishu_webhook_url", payload)
                self.assertNotIn("feishu_secret", payload)
                self.assertNotIn("token-xyz", repr(payload))
                self.assertNotIn("feishu-secret-value", repr(payload))

    def test_update_settings_rejects_invalid_feishu_webhook(self):
        from fastapi import HTTPException
        from server.app import SettingsPatch, update_settings

        body = SettingsPatch(feishu_webhook_url="http://evil.example/hook")
        with patch("server.app.config.get", side_effect=self._config_get), patch(
            "server.app.config.set"
        ) as set_mock:
            with self.assertRaises(HTTPException) as ctx:
                update_settings(body, request=None, user=self.user)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.status_code, 400)
        set_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
