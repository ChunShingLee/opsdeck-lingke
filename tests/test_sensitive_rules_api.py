"""敏感词/违规拦截规则管理 API 测试（与 /api/handoff/keywords 同权限模型）。

覆盖：GET 列表 / POST 新增 / PATCH 更新 / DELETE 删除 / import 批量 / test 在线评测 /
权限校验（写操作需 settings.manage）/ 写后热刷新检测器。

运行：.venv/bin/python -m unittest tests.test_sensitive_rules_api -v
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from core.di_container import container
from database.db_manager import DatabaseManager
from server.app import (
    SensitiveRuleBody,
    SensitiveRuleImportBody,
    SensitiveRuleTestBody,
    SensitiveRuleUpdateBody,
    add_sensitive_rule,
    delete_sensitive_rule,
    get_sensitive_rules,
    import_sensitive_rules,
    test_sensitive_rules,
    update_sensitive_rule,
)

OWNER = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}
VIEWER = {"id": 9, "username": "viewer", "role": "viewer", "shop_ids": []}


class MemoryCredentialStore:
    def new_reference(self): return "sensitive-api-ref"
    def put(self, reference, credentials): pass
    def get(self, reference): raise RuntimeError("not needed")
    def delete(self, reference): pass
    def exists(self, reference): return False


def _fake_request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


class SensitiveRuleApiTests(unittest.TestCase):
    """Mock db_manager 的 CRUD / 校验 / 权限测试。"""

    def _db(self, **kw):
        db = MagicMock(**kw)
        return db

    def test_list_returns_builtin_overview(self):
        db = self._db()
        db.get_all_sensitive_rules.return_value = []
        with patch("server.app.db_manager", db):
            result = get_sensitive_rules(user=OWNER)
        self.assertGreater(result["total"], 80)
        self.assertGreater(result["enabled"], 80)
        self.assertEqual(result["custom"], 0)
        self.assertTrue(any(c["key"] == "wechat" for c in result["categories"]))

    def test_add_rule_success_and_reload(self):
        db = self._db()
        db.get_sensitive_rule.side_effect = [
            None,  # 存在性检查
            {"id": 1, "rule_id": "c_test", "category": "contact", "label": "测试",
             "kind": "keyword", "pattern": "加小红书", "triggers": None,
             "enabled": True, "builtin": False},
        ]
        db.add_sensitive_rule.return_value = 1
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_sensitive_rules") as reload_mock:
            result = add_sensitive_rule(
                SensitiveRuleBody(
                    rule_id="c_test", category="contact", label="测试",
                    kind="keyword", pattern="加小红书",
                ),
                request=_fake_request(), user=OWNER,
            )
        db.add_sensitive_rule.assert_called_once()
        self.assertEqual(result["item"]["rule_id"], "c_test")
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_add_rule_duplicate_rejected(self):
        db = self._db()
        db.get_sensitive_rule.return_value = {"rule_id": "c_test"}
        with patch("server.app.db_manager", db), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                add_sensitive_rule(
                    SensitiveRuleBody(rule_id="c_test", category="x", label="x", kind="keyword", pattern="加微信"),
                    request=_fake_request(), user=OWNER,
                )
        self.assertEqual(ctx.exception.status_code, 409)

    def test_add_rule_invalid_regex_rejected(self):
        db = self._db()
        db.get_sensitive_rule.return_value = None
        with patch("server.app.db_manager", db), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                add_sensitive_rule(
                    SensitiveRuleBody(rule_id="c_bad", category="phone", label="x", kind="regex", pattern="(["),
                    request=_fake_request(), user=OWNER,
                )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_add_rule_contextual_requires_triggers(self):
        db = self._db()
        db.get_sensitive_rule.return_value = None
        with patch("server.app.db_manager", db), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                add_sensitive_rule(
                    SensitiveRuleBody(rule_id="c_ctx", category="contact", label="x", kind="contextual", pattern="线下"),
                    request=_fake_request(), user=OWNER,
                )
        self.assertEqual(ctx.exception.status_code, 400)

    def test_update_rule_success(self):
        db = self._db()
        db.get_sensitive_rule.side_effect = [
            {"id": 1, "rule_id": "c_test", "category": "contact", "label": "测试", "kind": "keyword", "pattern": "旧", "triggers": None, "enabled": True, "builtin": False},
            {"id": 1, "rule_id": "c_test", "category": "contact", "label": "新标签", "kind": "keyword", "pattern": "新词", "triggers": None, "enabled": True, "builtin": False},
        ]
        db.update_sensitive_rule.return_value = True
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_sensitive_rules") as reload_mock:
            result = update_sensitive_rule(
                "c_test",
                SensitiveRuleUpdateBody(pattern="新词", label="新标签"),
                request=_fake_request(), user=OWNER,
            )
        self.assertEqual(result["item"]["pattern"], "新词")
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_update_rule_not_found(self):
        db = self._db()
        db.get_sensitive_rule.return_value = None
        with patch("server.app.db_manager", db):
            with self.assertRaises(HTTPException) as ctx:
                update_sensitive_rule(
                    "c_none", SensitiveRuleUpdateBody(enabled=False),
                    request=_fake_request(), user=OWNER,
                )
        self.assertEqual(ctx.exception.status_code, 404)

    def test_delete_rule_success(self):
        db = self._db()
        db.get_sensitive_rule.return_value = {"id": 1, "rule_id": "c_test"}
        db.delete_sensitive_rule.return_value = True
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_sensitive_rules") as reload_mock:
            result = delete_sensitive_rule("c_test", request=_fake_request(), user=OWNER)
        self.assertTrue(result["ok"])
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_import_rules(self):
        db = self._db()
        db.get_all_sensitive_rules.return_value = []
        db.add_sensitive_rule.return_value = 1
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_sensitive_rules") as reload_mock:
            result = import_sensitive_rules(
                SensitiveRuleImportBody(text="加小红书||contact||小红书\n加抖音\n加微信"),
                request=_fake_request(), user=OWNER,
            )
        self.assertEqual(3, result["added"])
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_test_endpoint_reports_hit_miss(self):
        with patch("server.app.db_manager", self._db()):
            result = test_sensitive_rules(
                SensitiveRuleTestBody(texts=["加我微信", "微信支付可以吗", "V我"]),
                request=_fake_request(), user=OWNER,
            )
        self.assertEqual(3, result["total"])
        self.assertEqual(2, result["hit"])
        self.assertEqual(1, result["miss"])
        self.assertTrue(result["results"][0]["hit"])
        self.assertFalse(result["results"][1]["hit"])

    def test_viewer_cannot_write(self):
        db = self._db()
        with patch("server.app.db_manager", db):
            with self.assertRaises(HTTPException) as ctx:
                add_sensitive_rule(
                    SensitiveRuleBody(rule_id="c_v", category="x", label="x", kind="keyword", pattern="加微信"),
                    request=_fake_request(), user=VIEWER,
                )
        self.assertEqual(ctx.exception.status_code, 403)
        db.add_sensitive_rule.assert_not_called()


class SensitiveRuleApiDbIntegrationTests(unittest.TestCase):
    """真实临时 DB：写规则 -> reload -> 检测器生效。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "api.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        container.register_singleton(DatabaseManager, instance=self.manager)
        container._singletons.pop("DatabaseManager", None)

    def tearDown(self):
        self.temp.cleanup()

    def test_add_rule_then_reload_then_detect(self):
        from core.sensitive_word.service import sensitive_word_service

        with patch("server.app.db_manager", self.manager), patch("server.app.audit"):
            result = add_sensitive_rule(
                SensitiveRuleBody(
                    rule_id="c_live", category="contact", label="小红书",
                    kind="keyword", pattern="加小红书",
                ),
                request=_fake_request(), user=OWNER,
            )
        self.assertTrue(result["ok"])
        hits = sensitive_word_service.check_outbound("我们加小红书聊聊吧")
        self.assertTrue(any(h.rule_id == "c_live" for h in hits))
        # 删除后回退
        with patch("server.app.db_manager", self.manager), patch("server.app.audit"):
            delete_sensitive_rule("c_live", request=_fake_request(), user=OWNER)
        hits = sensitive_word_service.check_outbound("我们加小红书聊聊吧")
        self.assertFalse(any(h.rule_id == "c_live" for h in hits))


if __name__ == "__main__":
    unittest.main()
