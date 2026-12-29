import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from starlette.requests import Request

from server.app import AccountLoginBody, add_account, public_account_row, verify_account
from utils.credential_store import CredentialStoreError


class AccountManagementEndpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = Request({"type": "http", "method": "POST", "path": "/api/accounts/login", "headers": []})
        self.user = {"id": 1, "username": "owner", "role": "owner", "shop_ids": []}
        self.login_result = {
            "channel_name": "pinduoduo",
            "shop_id": "shop-test",
            "shop_name": "测试店铺",
            "user_id": "user-test",
            "username": "pdd-test",
            "password": "not-a-real-password",
            "cookies": {"session": "not-a-real-cookie"},
        }
        self.public_account = {
            "id": 9,
            "channel_name": "pinduoduo",
            "shop_id": "shop-test",
            "shop_name": "测试店铺",
            "shop_logo": None,
            "user_id": "user-test",
            "username": "pdd-test",
            "status": 1,
            "credential_storage": "macos-keychain",
            "credential_version": 1,
            "credentials_available": True,
            "runtime_ready": True,
            "runtime_blockers": [],
        }

    def assert_safe_public_account(self, account):
        for private_field in ("password", "cookies", "credential_ref"):
            self.assertNotIn(private_field, account)
        self.assertEqual("macos-keychain", account["credential_storage"])
        self.assertTrue(account["credentials_available"])
        self.assertIn("runtime_ready", account)
        self.assertIn("runtime_blockers", account)

    async def test_add_account_uses_visible_login_returns_public_schema_and_does_not_start_runtime(self):
        with patch("server.app.login_pdd", new=AsyncMock(return_value=self.login_result)) as login, patch(
            "server.app.persist_pdd_account", return_value=self.public_account
        ) as persist, patch("server.app.audit") as audit, patch("server.app.runtime_manager.start") as runtime_start:
            result = await add_account(
                AccountLoginBody(username="pdd-test", password="not-a-real-password", headless=False),
                self.request,
                self.user,
            )

        self.assertEqual(self.public_account, result)
        self.assert_safe_public_account(result)
        login.assert_awaited_once_with("pdd-test", "not-a-real-password", headless=False)
        persist.assert_called_once_with(self.login_result)
        audit.assert_called_once()
        runtime_start.assert_not_called()

    async def test_verify_account_returns_public_schema_and_does_not_start_runtime(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/accounts/shop-test/user-test/verify", "headers": []})
        stored_account = {
            "shop_id": "shop-test",
            "user_id": "user-test",
            "username": "pdd-test",
            "password": "stored-password",
            "credentials_available": True,
        }
        fake_db_manager = Mock()
        fake_db_manager.get_account.return_value = stored_account

        with patch("server.app.db_manager", fake_db_manager), patch(
            "server.app.login_pdd", new=AsyncMock(return_value=self.login_result)
        ) as login, patch(
            "server.app.persist_pdd_account", return_value=self.public_account
        ) as persist, patch("server.app.audit") as audit, patch("server.app.runtime_manager.start") as runtime_start:
            result = await verify_account("shop-test", "user-test", request, self.user)

        self.assertEqual(self.public_account, result)
        self.assert_safe_public_account(result)
        login.assert_awaited_once_with("pdd-test", "stored-password", headless=False)
        persist.assert_called_once_with(self.login_result)
        audit.assert_called_once()
        runtime_start.assert_not_called()

    async def test_verify_account_returns_generic_503_when_keychain_write_fails(self):
        request = Request({"type": "http", "method": "POST", "path": "/api/accounts/shop-test/user-test/verify", "headers": []})
        stored_account = {
            "shop_id": "shop-test", "user_id": "user-test", "username": "pdd-test",
            "password": "stored-password", "credentials_available": True,
        }
        login_result = {
            "channel_name": "pinduoduo", "shop_id": "shop-test", "shop_name": "测试店铺",
            "user_id": "user-test", "username": "pdd-test", "password": "refreshed-password", "cookies": {},
        }

        fake_db_manager = Mock()
        fake_db_manager.get_account.return_value = stored_account
        with patch("server.app.db_manager", fake_db_manager), patch(
            "server.app.login_pdd", new=AsyncMock(return_value=login_result)
        ), patch(
            "server.app.persist_pdd_account", side_effect=CredentialStoreError("internal secure store failure")
        ), patch("server.app.operations_service.create_alert") as create_alert, patch("server.app.audit") as audit:
            with self.assertRaises(HTTPException) as raised:
                await verify_account("shop-test", "user-test", request, self.user)

        self.assertEqual(503, raised.exception.status_code)
        self.assertEqual("macOS Keychain 不可用；请解锁登录钥匙串后重试", raised.exception.detail)
        self.assertNotIn("internal secure store failure", raised.exception.detail)
        create_alert.assert_called_once()
        audit.assert_not_called()


class PublicAccountSchemaTests(unittest.TestCase):
    def test_public_account_row_removes_all_secrets_and_adds_readiness(self):
        internal = {
            "channel_name": "pinduoduo",
            "shop_id": "shop-test",
            "shop_name": "测试店铺",
            "user_id": "user-test",
            "username": "pdd-test",
            "password": "secret-password",
            "cookies": {"session": "secret-cookie"},
            "credential_ref": "secret-keychain-reference",
            "credential_storage": "macos-keychain",
            "credential_version": 1,
            "credentials_available": True,
            "status": 1,
        }
        readiness = {"ready": False, "issues": ["测试阻断项"]}

        with patch("server.app.runtime_manager.readiness", return_value=readiness) as check:
            result = public_account_row(internal)

        for private_field in ("password", "cookies", "credential_ref"):
            self.assertNotIn(private_field, result)
        self.assertEqual("macos-keychain", result["credential_storage"])
        self.assertTrue(result["credentials_available"])
        self.assertFalse(result["runtime_ready"])
        self.assertEqual(["测试阻断项"], result["runtime_blockers"])
        check.assert_called_once_with(internal)


if __name__ == "__main__":
    unittest.main()
