import tempfile
import unittest
from pathlib import Path

from database.db_manager import DatabaseManager
from database.legacy_knowledge_service import LegacySQLiteKnowledgeReader
from database.models import CustomerServiceKnowledge, PlatformKnowledge, ProductKnowledge
from utils.obsidian_bridge import ObsidianBridge


class NonDestructiveKnowledgeSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.database = DatabaseManager(
            str(base / "legacy.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.database.add_shop("pinduoduo", "10001", "历史店铺", "")
        shop = self.database.get_shop("pinduoduo", "10001")
        self.db_shop_id = int(shop["id"])
        with self.database.session_scope() as session:
            session.add(
                CustomerServiceKnowledge(
                    shop_id=self.db_shop_id,
                    title="退款政策",
                    content="历史退款内容。",
                    tags="售后,退款",
                    enabled=True,
                )
            )
            session.add(
                ProductKnowledge(
                    shop_id=self.db_shop_id,
                    goods_id=88001,
                    goods_name="历史商品",
                    price="19.90",
                    specifications='{"规格":"1盒"}',
                    extracted_content="历史商品客服知识。",
                )
            )
            session.add(
                PlatformKnowledge(
                    shop_id=None,
                    title="平台发货规则",
                    content="全局平台规则。",
                    tags="平台,发货",
                    enabled=True,
                )
            )
        self.bridge = ObsidianBridge(base / "vault", db_manager=self.database)
        self.reader = LegacySQLiteKnowledgeReader(self.database)

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def _sqlite_snapshot(self):
        with self.database.Session() as session:
            customer = session.query(CustomerServiceKnowledge).order_by(CustomerServiceKnowledge.id).all()
            products = session.query(ProductKnowledge).order_by(ProductKnowledge.id).all()
            platform = session.query(PlatformKnowledge).order_by(PlatformKnowledge.id).all()
            return (
                [(row.id, row.title, row.content, row.tags, row.enabled) for row in customer],
                [
                    (
                        row.id,
                        row.goods_id,
                        row.goods_name,
                        row.price,
                        row.specifications,
                        row.extracted_content,
                    )
                    for row in products
                ],
                [
                    (row.id, row.shop_id, row.title, row.content, row.tags, row.enabled)
                    for row in platform
                ],
            )

    def test_syncs_three_sections_without_changing_sqlite_or_overwriting_notes(self):
        before = self._sqlite_snapshot()
        first = self.bridge.migrate_legacy_sqlite_shop(
            legacy_reader=self.reader,
            shop_raw_id="10001",
            shop_name="历史店铺",
        )
        self.assertEqual(3, first["exported"])
        self.assertEqual(1, first["platform"])
        self.assertEqual(1, first["customer_service"])
        self.assertEqual(1, first["products"])
        self.assertEqual(0, first["errors"])

        notes = {note.note_id: note for note in self.bridge.list_notes()}
        self.assertIn("sqlite-cs-1", notes)
        self.assertIn("sqlite-product-1", notes)
        self.assertIn("sqlite-platform-1", notes)
        self.assertEqual(1, notes["sqlite-cs-1"].sqlite_id)
        self.assertEqual("历史退款内容。", notes["sqlite-cs-1"].content)
        self.assertEqual("product", notes["sqlite-product-1"].note_type)
        self.assertEqual(88001, notes["sqlite-product-1"].goods_id)
        self.assertIn("历史商品客服知识", notes["sqlite-product-1"].content)
        self.assertIsNone(notes["sqlite-platform-1"].shop_id)

        self.bridge.update_note("sqlite-cs-1", content="用户在 Obsidian 中修改后的内容。")
        second = self.bridge.migrate_legacy_sqlite_shop(
            legacy_reader=self.reader,
            shop_raw_id="10001",
            shop_name="历史店铺",
        )
        self.assertEqual(0, second["exported"])
        self.assertEqual(3, second["skipped"])
        self.assertEqual(
            "用户在 Obsidian 中修改后的内容。",
            self.bridge.get_note("sqlite-cs-1").content,
        )
        self.assertEqual(before, self._sqlite_snapshot())

    def test_legacy_stable_ids_are_recognized_and_not_duplicated(self):
        self.bridge.create_note(
            shop_id="10001",
            title="退款政策",
            content="旧版 ID 下的人工审核内容。",
            tags=["售后"],
            note_type="cs",
            note_id="legacy-sqlite-cs-1",
        )
        result = self.bridge.migrate_legacy_sqlite_shop(
            legacy_reader=self.reader,
            shop_raw_id="10001",
            shop_name="历史店铺",
        )
        ids = {note.note_id for note in self.bridge.list_notes()}
        self.assertIn("legacy-sqlite-cs-1", ids)
        self.assertNotIn("sqlite-cs-1", ids)
        self.assertEqual(2, result["exported"])
        self.assertEqual(1, result["skipped"])
        self.assertEqual(
            "旧版 ID 下的人工审核内容。",
            self.bridge.get_note("legacy-sqlite-cs-1").content,
        )


if __name__ == "__main__":
    unittest.main()
