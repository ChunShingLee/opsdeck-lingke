import sqlite3
import tempfile
import unittest
import platform
import uuid
from pathlib import Path

from database.db_manager import DatabaseManager
from utils.credential_store import (
    AccountCredentials,
    CredentialNotFoundError,
    MacOSKeychainCredentialStore,
)


class MemoryCredentialStore:
    def __init__(self):
        self.items = {}
        self.next_id = 0
        self.put_count = 0

    def new_reference(self):
        self.next_id += 1
        return f"test-ref-{self.next_id}"

    def put(self, reference, credentials):
        self.put_count += 1
        self.items[reference] = AccountCredentials(
            password=credentials.password,
            cookies=credentials.cookies,
        )

    def get(self, reference):
        if reference not in self.items:
            raise CredentialNotFoundError("missing")
        return self.items[reference]

    def delete(self, reference):
        self.items.pop(reference, None)

    def exists(self, reference):
        return reference in self.items


class AccountCredentialStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp.name) / "accounts.db")
        self.store = MemoryCredentialStore()

    def tearDown(self):
        self.temp.cleanup()

    def _manager(self, migrate=True):
        manager = DatabaseManager(
            self.db_path,
            credential_store=self.store,
            migrate_legacy_credentials=migrate,
        )
        manager.add_shop("pinduoduo", "shop-test", "测试店铺", None)
        return manager

    def test_new_account_keeps_only_opaque_reference_in_sqlite(self):
        manager = self._manager()
        self.assertTrue(
            manager.add_account(
                "pinduoduo",
                "shop-test",
                "user-test",
                "operator-test",
                "test-password-value",
                {"session": "test-cookie-value"},
            )
        )

        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT password, cookies, credential_ref, credential_version FROM accounts"
            ).fetchone()
        self.assertEqual("", row[0])
        self.assertIsNone(row[1])
        self.assertTrue(row[2].startswith("test-ref-"))
        self.assertEqual(1, row[3])

        account = manager.get_account("pinduoduo", "shop-test", "user-test")
        self.assertEqual("test-password-value", account["password"])
        self.assertEqual({"session": "test-cookie-value"}, account["cookies"])
        self.assertTrue(account["credentials_available"])
        self.assertEqual("macos-keychain", account["credential_storage"])
        self.assertEqual(
            {"total": 1, "keychain": 1, "legacy_plaintext": 0, "missing": 0},
            manager.account_credential_status(),
        )

    def test_cookie_update_preserves_password_and_delete_cleans_keychain(self):
        manager = self._manager()
        manager.add_account(
            "pinduoduo", "shop-test", "user-test", "operator-test",
            "test-password-value", {"session": "before"},
        )
        before = manager.get_account("pinduoduo", "shop-test", "user-test")
        reference = before["credential_ref"]

        self.assertTrue(
            manager.update_account_cookies(
                "pinduoduo", "shop-test", "user-test", {"session": "after"}
            )
        )
        after = manager.get_account("pinduoduo", "shop-test", "user-test")
        self.assertEqual("test-password-value", after["password"])
        self.assertEqual({"session": "after"}, after["cookies"])
        self.assertTrue(self.store.exists(reference))

        self.assertTrue(manager.delete_account("pinduoduo", "shop-test", "user-test"))
        self.assertFalse(self.store.exists(reference))

    def test_delete_shop_cleans_all_associated_keychain_items(self):
        manager = self._manager()
        manager.add_account(
            "pinduoduo", "shop-test", "user-one", "operator-one",
            "password-one", {"session": "cookie-one"},
        )
        manager.add_account(
            "pinduoduo", "shop-test", "user-two", "operator-two",
            "password-two", {"session": "cookie-two"},
        )
        references = set(self.store.items)
        self.assertEqual(2, len(references))

        self.assertTrue(manager.delete_shop("pinduoduo", "shop-test"))
        self.assertFalse(any(self.store.exists(reference) for reference in references))
        self.assertIsNone(manager.get_shop("pinduoduo", "shop-test"))

    def test_delete_channel_cleans_all_associated_keychain_items(self):
        manager = self._manager()
        manager.add_shop("pinduoduo", "shop-two", "第二店铺", None)
        manager.add_account(
            "pinduoduo", "shop-test", "user-one", "operator-one",
            "password-one", {"session": "cookie-one"},
        )
        manager.add_account(
            "pinduoduo", "shop-two", "user-two", "operator-two",
            "password-two", {"session": "cookie-two"},
        )
        references = set(self.store.items)
        self.assertEqual(2, len(references))

        self.assertTrue(manager.delete_channel("pinduoduo"))
        self.assertFalse(any(self.store.exists(reference) for reference in references))
        self.assertIsNone(manager.get_channel("pinduoduo"))

    def test_legacy_plaintext_migration_is_one_way_and_idempotent(self):
        manager = self._manager(migrate=False)
        shop = manager.get_shop("pinduoduo", "shop-test")
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                INSERT INTO accounts
                    (shop_id, user_id, username, password, cookies, status, credential_ref, credential_version)
                VALUES (?, ?, ?, ?, ?, ?, NULL, 0)
                """,
                (
                    shop["id"],
                    "legacy-user",
                    "legacy-operator",
                    "legacy-password-value",
                    '{"session":"legacy-cookie-value"}',
                    1,
                ),
            )
            connection.commit()
        manager.engine.dispose()

        migrated = DatabaseManager(
            self.db_path,
            credential_store=self.store,
            migrate_legacy_credentials=True,
        )
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT password, cookies, credential_ref, credential_version FROM accounts"
            ).fetchone()
        self.assertEqual("", row[0])
        self.assertIsNone(row[1])
        self.assertIsNotNone(row[2])
        self.assertEqual(1, row[3])
        self.assertEqual(1, self.store.put_count)

        account = migrated.get_account("pinduoduo", "shop-test", "legacy-user")
        self.assertEqual("legacy-password-value", account["password"])
        self.assertEqual('{"session":"legacy-cookie-value"}', account["cookies"])

        result = migrated.migrate_legacy_account_credentials()
        self.assertEqual(0, result["migrated"])
        self.assertEqual(1, result["already_secure"])
        self.assertEqual(1, self.store.put_count)

    def test_missing_keychain_item_never_falls_back_to_sqlite_plaintext(self):
        manager = self._manager()
        manager.add_account(
            "pinduoduo", "shop-test", "user-test", "operator-test",
            "test-password-value", {"session": "present"},
        )
        account = manager.get_account("pinduoduo", "shop-test", "user-test")
        self.store.delete(account["credential_ref"])

        missing = manager.get_account("pinduoduo", "shop-test", "user-test")
        self.assertIsNone(missing["password"])
        self.assertIsNone(missing["cookies"])
        self.assertFalse(missing["credentials_available"])
        self.assertEqual(1, manager.account_credential_status()["missing"])


class MacOSKeychainIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(platform.system() == "Darwin", "requires macOS Keychain")
    def test_ephemeral_round_trip(self):
        store = MacOSKeychainCredentialStore(
            service=f"com.pdd.operations.tests.{uuid.uuid4().hex}"
        )
        reference = store.new_reference()
        try:
            store.put(
                reference,
                AccountCredentials(
                    password="ephemeral-password",
                    cookies={"session": "ephemeral-cookie"},
                ),
            )
            loaded = store.get(reference)
            self.assertEqual("ephemeral-password", loaded.password)
            self.assertEqual({"session": "ephemeral-cookie"}, loaded.cookies)
            self.assertTrue(store.exists(reference))
        finally:
            store.delete(reference)
        self.assertFalse(store.exists(reference))


if __name__ == "__main__":
    unittest.main()
