import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QPushButton

from ui.commerce_ui import AfterSalesCenterUI
from ui.log_ui import LogUI, _safe_detail


ROOT = Path(__file__).resolve().parents[1]


class FakeAPIClient:
    def __init__(self, permissions, responses=None):
        self.permissions = set(permissions)
        self.responses = dict(responses or {})
        self.calls = []

    def has_permission(self, permission):
        return permission in self.permissions or "*" in self.permissions

    def require_permission(self, permission):
        if not self.has_permission(permission):
            raise AssertionError(f"unexpected permission request: {permission}")

    def get(self, path, **kwargs):
        self.calls.append(("GET", path, kwargs))
        if path == "/api/shops":
            return {"items": []}
        return self.responses.get(path, {"items": []})


class PyQtRBACParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_ticket_reader_only_sees_ticket_and_filtered_workbench_tabs(self):
        client = FakeAPIClient(
            {"ticket.read"},
            {
                "/api/work-orders": {"items": []},
                "/api/commerce/workbench": {"items": []},
            },
        )
        view = AfterSalesCenterUI(api_client=client)
        self.addCleanup(view.deleteLater)

        self.assertEqual(["tickets", "workbench"], view.visible_tab_keys)
        self.assertEqual(["工单", "处理台"], [view.tabs.tabText(i) for i in range(view.tabs.count())])
        self.assertEqual("tickets", view.current_key())
        self.assertIn(("GET", "/api/work-orders", {"params": {"limit": 1000}, "timeout": 30}), client.calls)

        view.tabs.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual("workbench", view.current_key())
        self.assertIn(("GET", "/api/commerce/workbench", {"params": {"limit": 1000}, "timeout": 30}), client.calls)

    def test_workbench_manage_permission_is_resource_specific(self):
        mapping = {
            "after_sales": "aftersales.manage",
            "ticket": "ticket.manage",
            "appeal": "appeal.manage",
            "reconsideration": "appeal.manage",
        }
        for resource_type, expected in mapping.items():
            with self.subTest(resource_type=resource_type):
                self.assertEqual(expected, AfterSalesCenterUI.work_item_manage_permission({"resource_type": resource_type}))

    def test_log_ui_reads_unified_audit_with_fixed_limit_and_has_no_clear_action(self):
        client = FakeAPIClient(
            {"audit.read"},
            {
                "/api/audit": {
                    "items": [
                        {
                            "created_at": "2026-07-15T01:02:03",
                            "username": "owner",
                            "action": "ticket.preview",
                            "resource_type": "ticket",
                            "resource_id": "T-1",
                            "shop_id": "shop-1",
                            "detail": '{"password":"secret","result":"ok"}',
                            "ip_address": "127.0.0.1",
                        }
                    ]
                }
            },
        )
        view = LogUI(api_client=client)
        self.addCleanup(view.deleteLater)

        self.assertIn(("GET", "/api/audit", {"params": {"limit": 500}, "timeout": 20}), client.calls)
        self.assertEqual(1, view.table.rowCount())
        self.assertIn("[已隐藏]", view.table.item(0, 6).text())
        button_texts = {button.text() for button in view.findChildren(QPushButton)}
        self.assertIn("刷新", button_texts)
        self.assertFalse(any("清空" in text or "删除" in text for text in button_texts))

    def test_audit_detail_masks_nested_and_free_text_secrets(self):
        detail = _safe_detail({
            "token": "top-secret",
            "nested": {"cookie": "sid=123", "message": "Authorization: Bearer abc.def"},
        })
        self.assertNotIn("top-secret", detail)
        self.assertNotIn("sid=123", detail)
        self.assertNotIn("abc.def", detail)
        self.assertGreaterEqual(detail.count("[已隐藏]"), 3)

    def test_main_window_reuses_the_same_api_client_for_audit(self):
        source = (ROOT / "ui" / "main_ui.py").read_text(encoding="utf-8")
        self.assertIn("LogUI(self, api_client=self.api_client)", source)
        self.assertIn('"操作审计", "audit.read"', source)

    def test_resource_level_after_sales_permissions_are_enforced_not_collapsed(self):
        """售后/工单/申诉必须各自独立鉴权，不能塌缩成一个粗粒度权限。

        原用例把 PyQt、Web、SwiftUI 三端源码 grep 一遍来"保证"一致。SwiftUI 端已归档，
        且 grep 源码字符串证明不了权限真的生效 —— 本文件上方那些实例化控件、
        断言可见 tab 的用例才证明得了。这里只保留后端 RBAC 这个唯一权威事实源。
        """
        from server.rbac import permissions_for

        granular = ("aftersales.read", "ticket.read", "appeal.read",
                    "aftersales.manage", "ticket.manage", "appeal.manage")
        owner = set(permissions_for("owner"))
        self.assertTrue(owner, "owner 角色权限为空，RBAC 表可能已损坏")
        for permission in granular:
            with self.subTest(permission=permission):
                # owner 可能持通配 '*'；两种表达都算授予
                self.assertTrue(
                    "*" in owner or permission in owner,
                    f"owner 未获得 {permission}",
                )

        viewer = set(permissions_for("viewer"))
        self.assertNotIn("*", viewer)
        for permission in ("aftersales.manage", "ticket.manage", "appeal.manage"):
            with self.subTest(role="viewer", permission=permission):
                self.assertNotIn(permission, viewer, "viewer 不应拥有写权限")


if __name__ == "__main__":
    unittest.main()
