import inspect
import unittest

from fastapi.params import Depends

from server.app import app
from server.rbac import PERMISSIONS, filter_shop_ids, has_permission


EXPECTED_PERMISSIONS = {
    "admin": {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "account.manage", "runtime.control",
        "alert.read", "alert.resolve", "knowledge.read", "knowledge.write", "report.read", "report.generate",
        "user.manage", "audit.read", "settings.manage",
        "order.read", "order.sync", "aftersales.read", "aftersales.manage",
        "ticket.read", "ticket.manage", "appeal.read", "appeal.manage",
    },
    "manager": {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "runtime.control",
        "alert.read", "alert.resolve", "knowledge.read", "knowledge.write", "report.read", "report.generate",
        "order.read", "order.sync", "aftersales.read", "aftersales.manage",
        "ticket.read", "ticket.manage", "appeal.read", "appeal.manage",
    },
    "agent": {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "alert.read", "alert.resolve",
        "knowledge.read", "report.read", "order.read", "aftersales.read", "ticket.read", "appeal.read",
    },
    "viewer": {"dashboard.read", "conversation.read", "shop.read", "alert.read", "report.read", "order.read", "aftersales.read", "ticket.read", "appeal.read"},
}

EXPECTED_ROUTE_PERMISSIONS = {
    ("GET", "/api/system/status"): "dashboard.read",
    ("GET", "/api/settings"): "settings.manage",
    ("PATCH", "/api/settings"): "settings.manage",
    ("POST", "/api/notifications/feishu/test"): "settings.manage",
    ("GET", "/api/knowledge"): "knowledge.read",
    ("POST", "/api/knowledge"): "knowledge.write",
    ("PATCH", "/api/knowledge/{knowledge_id}"): "knowledge.write",
    ("DELETE", "/api/knowledge/{knowledge_id}"): "knowledge.write",
    ("POST", "/api/knowledge/scan"): "knowledge.write",
    ("POST", "/api/knowledge/import-obsidian"): "knowledge.write",
    ("POST", "/api/knowledge/ingest/upload"): "knowledge.write",
    ("POST", "/api/knowledge/ingest/url"): "knowledge.write",
    ("GET", "/api/knowledge/ingest/{job_id}"): "knowledge.write",
    ("POST", "/api/knowledge/migrate-sqlite"): "settings.manage",
    ("GET", "/api/dashboard"): "dashboard.read",
    ("POST", "/api/accounts/login"): "account.manage",
    ("POST", "/api/accounts/{shop_id}/{user_id}/verify"): "account.manage",
    ("DELETE", "/api/accounts/{shop_id}/{user_id}"): "account.manage",
    ("GET", "/api/shops"): "shop.read",
    ("GET", "/api/conversations"): "conversation.read",
    ("GET", "/api/conversations/threads"): "conversation.read",
    ("GET", "/api/conversations/thread"): "conversation.read",
    ("GET", "/api/conversations/context"): "conversation.read",
    ("POST", "/api/conversations/reply"): "conversation.reply",
    ("POST", "/api/conversations/transfer"): "conversation.reply",
    ("GET", "/api/alerts"): "alert.read",
    ("POST", "/api/alerts/{alert_id}/resolve"): "alert.resolve",
    ("GET", "/api/runtime"): "shop.read",
    ("POST", "/api/runtime/start"): "runtime.control",
    ("POST", "/api/runtime/stop"): "runtime.control",
    ("POST", "/api/runtime/start-all"): "runtime.control",
    ("POST", "/api/runtime/stop-all"): "runtime.control",
    ("GET", "/api/commerce/summary"): {
        "order.read", "aftersales.read", "ticket.read", "appeal.read",
    },
    ("GET", "/api/orders"): "order.read",
    ("POST", "/api/orders/sync"): "order.sync",
    ("GET", "/api/aftersales"): "aftersales.read",
    ("POST", "/api/aftersales/sync"): "aftersales.manage",
    ("GET", "/api/work-orders"): "ticket.read",
    ("POST", "/api/work-orders/sync"): "ticket.manage",
    ("GET", "/api/appeals"): "appeal.read",
    ("POST", "/api/appeals/sync"): "appeal.manage",
    ("GET", "/api/commerce/workbench"): {
        "aftersales.read", "ticket.read", "appeal.read",
    },
    ("PUT", "/api/commerce/workbench"): {
        "aftersales.manage", "ticket.manage", "appeal.manage",
    },
    ("POST", "/api/commerce/workbench/preview"): {
        "aftersales.manage", "ticket.manage", "appeal.manage",
    },
    ("POST", "/api/commerce/workbench/confirm"): {
        "aftersales.manage", "ticket.manage", "appeal.manage",
    },
    ("GET", "/api/users"): "user.manage",
    ("POST", "/api/users"): "user.manage",
    ("PATCH", "/api/users/{user_id}"): "user.manage",
    ("GET", "/api/audit"): "audit.read",
    ("GET", "/api/reports"): "report.read",
    ("POST", "/api/reports/generate"): "report.generate",
    ("GET", "/api/diagnosis"): "dashboard.read",
    ("POST", "/api/diagnosis/run"): "report.generate",
    ("GET", "/api/actions"): "dashboard.read",
    ("POST", "/api/actions"): "alert.resolve",
    ("PATCH", "/api/actions/{action_id}"): "alert.resolve",
}


def _required_permissions(endpoint):
    for parameter in inspect.signature(endpoint).parameters.values():
        default = parameter.default
        if not isinstance(default, Depends) or default.dependency is None:
            continue
        declared = getattr(default.dependency, "required_permissions", None)
        if declared:
            return frozenset(declared)
        closure = default.dependency.__closure__ or ()
        found = set()
        for cell in closure:
            value = cell.cell_contents
            if isinstance(value, str) and "." in value:
                found.add(value)
            elif isinstance(value, (tuple, list, set, frozenset)):
                found.update(item for item in value if isinstance(item, str) and "." in item)
        if found:
            return frozenset(found)
    return frozenset()


def _permission_set(value):
    return frozenset({value} if isinstance(value, str) else value)


class RBACAccountPermissionTests(unittest.TestCase):
    def test_only_owner_and_admin_manage_accounts(self):
        self.assertTrue(has_permission("owner", "account.manage"))
        self.assertTrue(has_permission("admin", "account.manage"))
        for role in ("manager", "agent", "viewer"):
            self.assertFalse(has_permission(role, "account.manage"), role)

    def test_complete_role_permission_matrix(self):
        self.assertEqual({"*"}, {str(x) for x in PERMISSIONS[next(role for role in PERMISSIONS if role.value == "owner")]})
        for role, expected in EXPECTED_PERMISSIONS.items():
            actual = {permission for permission in expected if has_permission(role, permission)}
            self.assertEqual(expected, actual, role)
            all_non_owner = set().union(*EXPECTED_PERMISSIONS.values())
            denied = all_non_owner - expected
            for permission in denied:
                self.assertFalse(has_permission(role, permission), f"{role} unexpectedly has {permission}")

    def test_shop_scope_rules(self):
        self.assertIsNone(filter_shop_ids("owner", [], None))
        self.assertIsNone(filter_shop_ids("admin", [], "all"))
        self.assertEqual({"shop-2"}, filter_shop_ids("manager", ["shop-1", "shop-2"], "shop-2"))
        self.assertEqual(set(), filter_shop_ids("agent", ["shop-1"], "shop-2"))
        self.assertEqual({"shop-1"}, filter_shop_ids("viewer", ["shop-1"], None))

    def test_every_management_endpoint_keeps_its_required_permission(self):
        actual = {}
        for route in app.routes:
            path = getattr(route, "path", None)
            endpoint = getattr(route, "endpoint", None)
            if not path or endpoint is None:
                continue
            permissions = _required_permissions(endpoint)
            if permissions:
                for method in route.methods or ():
                    actual[(method, path)] = permissions
        for key, expected in EXPECTED_ROUTE_PERMISSIONS.items():
            with self.subTest(route=key):
                self.assertEqual(_permission_set(expected), actual.get(key))


if __name__ == "__main__":
    unittest.main()
