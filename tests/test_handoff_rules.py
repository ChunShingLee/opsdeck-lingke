"""转人工规则 API 测试：关键词硬规则 CRUD / 批量导入 / 权限 + handoff_rules 保存读回。

运行：.venv/bin/python -m unittest tests.test_handoff_rules -v
"""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from server.app import (
    KeywordBody,
    KeywordImportBody,
    KeywordUpdateBody,
    SettingsPatch,
    add_handoff_keyword,
    delete_handoff_keyword,
    get_handoff_keywords,
    import_handoff_keywords,
    settings,
    update_handoff_keyword,
    update_settings,
)

OWNER = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}
VIEWER = {"id": 9, "username": "viewer", "role": "viewer", "shop_ids": []}


def _fake_request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def _fake_db(keywords):
    """构造与 db_manager 关键词接口一致的 fake。"""
    db = MagicMock()
    db.get_all_keywords.return_value = keywords
    return db


class HandoffKeywordReadTests(unittest.TestCase):
    """GET /api/handoff/keywords"""

    def test_list_keywords_with_stats(self):
        db = _fake_db([{"id": 1, "keyword": "退款"}, {"id": 2, "keyword": "转人工"}])
        with patch("server.app.db_manager", db), \
             patch("server.app._keyword_hit_count", return_value=5):
            result = get_handoff_keywords(user=OWNER)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["enabled"], 2)
        self.assertEqual(result["recent_hits"], 5)
        self.assertEqual(len(result["items"]), 2)
        self.assertEqual(result["items"][0]["keyword"], "退款")

    def test_list_keywords_no_stats_available(self):
        db = _fake_db([{"id": 1, "keyword": "投诉"}])
        with patch("server.app.db_manager", db), \
             patch("server.app._keyword_hit_count", return_value=None):
            result = get_handoff_keywords(user=OWNER)
        self.assertIsNone(result["recent_hits"])


class HandoffKeywordCreateTests(unittest.TestCase):
    """POST /api/handoff/keywords"""

    def test_add_keyword_success(self):
        db = _fake_db([])
        db.add_keyword.return_value = True
        db.get_keyword.return_value = {"id": 10, "keyword": "过敏"}
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_keyword_handler") as reload_mock:
            result = add_handoff_keyword(KeywordBody(keyword="  过敏 "), request=_fake_request(), user=OWNER)
        db.add_keyword.assert_called_once_with("过敏")
        self.assertEqual(result["item"]["keyword"], "过敏")
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_add_keyword_duplicate_rejected(self):
        db = _fake_db([])
        db.add_keyword.return_value = False
        with patch("server.app.db_manager", db), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                add_handoff_keyword(KeywordBody(keyword="退款"), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_add_keyword_empty_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            add_handoff_keyword(KeywordBody(keyword="   "), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_add_keyword_too_long_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            add_handoff_keyword(KeywordBody(keyword="长" * 101), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 400)


class HandoffKeywordUpdateTests(unittest.TestCase):
    """PATCH /api/handoff/keywords/{keyword_id}"""

    def test_update_keyword_success(self):
        db = _fake_db([])
        db.get_keyword_by_id.return_value = {"id": 3, "keyword": "旧词"}
        db.update_keyword.return_value = True
        db.get_keyword.return_value = {"id": 3, "keyword": "新词"}
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_keyword_handler") as reload_mock:
            result = update_handoff_keyword(3, KeywordUpdateBody(keyword="新词"), request=_fake_request(), user=OWNER)
        db.update_keyword.assert_called_once_with("旧词", "新词")
        self.assertEqual(result["item"]["keyword"], "新词")
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_update_keyword_not_found(self):
        db = _fake_db([])
        db.get_keyword_by_id.return_value = None
        with patch("server.app.db_manager", db):
            with self.assertRaises(HTTPException) as ctx:
                update_handoff_keyword(999, KeywordUpdateBody(keyword="x"), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_update_keyword_conflict(self):
        db = _fake_db([])
        db.get_keyword_by_id.return_value = {"id": 3, "keyword": "旧词"}
        db.update_keyword.return_value = False
        with patch("server.app.db_manager", db), patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                update_handoff_keyword(3, KeywordUpdateBody(keyword="已存在"), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 409)


class HandoffKeywordDeleteTests(unittest.TestCase):
    """DELETE /api/handoff/keywords/{keyword_id}"""

    def test_delete_keyword_success(self):
        db = _fake_db([])
        db.get_keyword_by_id.return_value = {"id": 5, "keyword": "烂"}
        db.delete_keyword.return_value = True
        with patch("server.app.db_manager", db), \
             patch("server.app.audit") as audit_mock, \
             patch("server.app._reload_keyword_handler") as reload_mock:
            result = delete_handoff_keyword(5, request=_fake_request(), user=OWNER)
        db.delete_keyword.assert_called_once_with("烂")
        self.assertTrue(result["ok"])
        audit_mock.assert_called_once()
        reload_mock.assert_called_once()

    def test_delete_keyword_not_found(self):
        db = _fake_db([])
        db.get_keyword_by_id.return_value = None
        with patch("server.app.db_manager", db):
            with self.assertRaises(HTTPException) as ctx:
                delete_handoff_keyword(999, request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 404)


class HandoffKeywordImportTests(unittest.TestCase):
    """POST /api/handoff/keywords/import — 换行 / 英文逗号 / 中文逗号切分 + 去重"""

    def test_import_splits_by_newline_and_commas(self):
        db = _fake_db([])
        db.get_all_keywords.return_value = []
        db.add_keyword.return_value = True
        db.get_keyword.side_effect = lambda kw: {"id": 1, "keyword": kw}
        with patch("server.app.db_manager", db), \
             patch("server.app.audit"), \
             patch("server.app._reload_keyword_handler"):
            result = import_handoff_keywords(
                KeywordImportBody(text="假货\n破损,漏发，少件"),
                request=_fake_request(), user=OWNER,
            )
        self.assertEqual(result["added"], 4)
        self.assertEqual(result["skipped_duplicate"], 0)
        added = [c.args[0] for c in db.add_keyword.call_args_list]
        self.assertEqual(sorted(added), sorted(["假货", "破损", "漏发", "少件"]))

    def test_import_deduplicates_within_batch_and_existing(self):
        db = _fake_db([])
        db.get_all_keywords.return_value = [{"id": 1, "keyword": "退款"}]
        db.add_keyword.return_value = True
        db.get_keyword.side_effect = lambda kw: {"id": 2, "keyword": kw}
        with patch("server.app.db_manager", db), \
             patch("server.app.audit"), \
             patch("server.app._reload_keyword_handler"):
            result = import_handoff_keywords(
                KeywordImportBody(text="退款,退款，退款\n投诉"),
                request=_fake_request(), user=OWNER,
            )
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["skipped_duplicate"], 3)
        db.add_keyword.assert_called_once_with("投诉")

    def test_import_respects_batch_limit(self):
        db = _fake_db([])
        db.get_all_keywords.return_value = []
        db.add_keyword.return_value = True
        db.get_keyword.side_effect = lambda kw: {"id": 1, "keyword": kw}
        text = ",".join(f"词{i}" for i in range(201))
        with patch("server.app.db_manager", db), \
             patch("server.app.audit"), \
             patch("server.app._reload_keyword_handler"):
            with self.assertRaises(HTTPException) as ctx:
                import_handoff_keywords(KeywordImportBody(text=text), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_import_empty_text(self):
        with patch("server.app.audit"):
            with self.assertRaises(HTTPException) as ctx:
                import_handoff_keywords(KeywordImportBody(text=" , \n ，"), request=_fake_request(), user=OWNER)
        self.assertEqual(ctx.exception.status_code, 400)


class HandoffPermissionTests(unittest.TestCase):
    """服务端权限校验：viewer 无 settings.manage，写操作必须 403"""

    def _assert_forbidden(self, fn, *args, **kwargs):
        with self.assertRaises(HTTPException) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_viewer_cannot_write_keywords(self):
        from server.rbac import has_permission

        self.assertFalse(has_permission("viewer", "settings.manage"))
        db = _fake_db([{"id": 1, "keyword": "退款"}])
        db.add_keyword.return_value = True
        db.get_keyword.return_value = {"id": 2, "keyword": "x"}
        db.get_keyword_by_id.return_value = {"id": 1, "keyword": "退款"}
        db.update_keyword.return_value = True
        db.delete_keyword.return_value = True
        guard = patch("server.app._require_handoff_manage", side_effect=HTTPException(403, "无此操作权限"))
        with patch("server.app.db_manager", db), guard, patch("server.app.audit"):
            self._assert_forbidden(add_handoff_keyword, KeywordBody(keyword="x"), request=_fake_request(), user=VIEWER)
            self._assert_forbidden(update_handoff_keyword, 1, KeywordUpdateBody(keyword="y"), request=_fake_request(), user=VIEWER)
            self._assert_forbidden(delete_handoff_keyword, 1, request=_fake_request(), user=VIEWER)
            self._assert_forbidden(import_handoff_keywords, KeywordImportBody(text="x"), request=_fake_request(), user=VIEWER)

    def test_route_dependencies_declare_settings_manage(self):
        """路由级 Depends 必须声明 settings.manage（防止只靠前端隐藏按钮）。"""
        from server.app import app as fastapi_app

        targets = {
            ("POST", "/api/handoff/keywords"),
            ("PATCH", "/api/handoff/keywords/{keyword_id}"),
            ("DELETE", "/api/handoff/keywords/{keyword_id}"),
            ("POST", "/api/handoff/keywords/import"),
        }
        from fastapi.routing import APIRoute

        found = set()
        for route in fastapi_app.routes:
            if not isinstance(route, APIRoute):
                continue
            key = (sorted(route.methods or [])[0], route.path)
            if key not in targets:
                continue
            perms = []
            for dep in getattr(route, "dependant", None) and route.dependant.dependencies or []:
                call = getattr(dep, "call", None)
                if call and hasattr(call, "required_permissions"):
                    perms.extend(call.required_permissions)
            if "settings.manage" in perms:
                found.add(key)
        self.assertEqual(found, targets, f"缺少 settings.manage 依赖的路由: {targets - found}")


class HandoffRulesSettingsTests(unittest.TestCase):
    """PATCH /api/settings 保存 prompt_handoff_rules 后 GET 能读回"""

    OBSIDIAN = {"enabled": True, "vault_path": "/tmp/test-vault", "root": "PDD客服"}

    @staticmethod
    def _config_get(key, default=None):
        values = {
            "llm.api_key": "sk-test",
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
            "prompt.handoff_rules": ["客户主动要求人工 → 转人工"],
            "obsidian.enabled": True,
            "obsidian.vault_path": "/tmp/test-vault",
        }
        return values.get(key, default)

    def test_patch_handoff_rules_saves_and_reads_back(self):
        new_rules = [
            "客户明确要求人工/主管/投诉 → 立即转人工",
            "退款、投诉、纠纷、过敏、开票、改地址等高风险事项 → 转人工",
            "客户反复要求精确承诺且无法确认 → 转人工",
        ]
        body = SettingsPatch(prompt_handoff_rules=new_rules)
        store = {
            "prompt.handoff_rules": ["客户主动要求人工 → 转人工"],
            "obsidian.enabled": True,
            "obsidian.vault_path": "/tmp/test-vault",
        }

        def fake_get(key, default=None):
            if key in store:
                return store[key]
            return self._config_get(key, default)

        def fake_set(key, value, save=False):
            store[key] = value

        with patch("server.app.config.get", side_effect=fake_get), \
             patch("server.app.config.set", side_effect=fake_set), \
             patch("server.app.config.save"), \
             patch("server.app.load_obsidian_config", return_value=self.OBSIDIAN), \
             patch("server.app.audit"):
            result = update_settings(body, request=_fake_request(), user=OWNER)

        self.assertEqual(store.get("prompt.handoff_rules"), new_rules)
        # GET /api/settings 返回更新后的 handoff_rules（update_settings 返回 settings() 结果）
        self.assertEqual(result["prompt"]["handoff_rules"], new_rules)

    def test_settings_get_returns_handoff_rules(self):
        with patch("server.app.config.get", side_effect=self._config_get), \
             patch("server.app.load_obsidian_config", return_value=self.OBSIDIAN):
            result = settings(OWNER)
        self.assertEqual(result["prompt"]["handoff_rules"], ["客户主动要求人工 → 转人工"])


if __name__ == "__main__":
    unittest.main()
