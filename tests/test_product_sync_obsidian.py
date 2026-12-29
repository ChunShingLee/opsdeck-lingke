import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from database.db_manager import DatabaseManager
from database.knowledge_service import KnowledgeService
from database.models import ProductKnowledge
from database.product_sync import ProductSyncService
from utils.obsidian_bridge import ObsidianBridge


class _FakeProductManager:
    def __init__(self, shop_id, user_id):
        self.shop_id = shop_id
        self.user_id = user_id

    def get_product_list(self, page, size):
        if page == 1:
            return {
                "success": True,
                "total": 1,
                "products": [
                    {
                        "goods_id": 10001,
                        "goods_name": "测试商品",
                        "price": "19.90",
                        "sold_quantity": 12,
                    }
                ],
            }
        return {"success": True, "total": 1, "products": []}

    def get_product_detail(self, goods_id):
        return {
            "success": True,
            "product_info": {"specifications": [{"name": "规格", "value": "1盒"}]},
        }


class ProductSyncObsidianPrimaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.database = DatabaseManager(
            str(base / "sync.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.database.add_shop("pinduoduo", "20001", "同步测试店铺", "")
        self.shop_db_id = int(self.database.get_shop("pinduoduo", "20001")["id"])
        self.bridge = ObsidianBridge(base / "vault", db_manager=self.database)
        self.knowledge = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=self.bridge,
        )
        self.service = ProductSyncService(
            knowledge_service=self.knowledge,
            request_delay=0,
        )

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def test_product_sync_writes_obsidian_and_refreshes_sqlite_projection(self):
        extractor = AsyncMock(return_value="适合用于客服回答的真实商品知识。")
        with patch("database.product_sync.ProductManager", _FakeProductManager):
            with patch.object(self.service, "_extract_product_knowledge", extractor):
                progress = asyncio.run(
                    self.service.sync_shop(
                        shop_id=20001,
                        shop_db_id=self.shop_db_id,
                        user_id="tester",
                        is_full_sync=True,
                    )
                )

        self.assertEqual("completed", progress.phase)
        self.assertEqual(1, progress.platform_total)
        self.assertEqual(1, progress.fetched)
        self.assertEqual(1, progress.scheduled)
        self.assertEqual(0, progress.skipped)
        self.assertEqual(1, progress.success)
        self.assertEqual(0, progress.failed)
        extractor.assert_awaited_once()

        with self.database.Session() as session:
            row = session.query(ProductKnowledge).filter_by(
                shop_id=self.shop_db_id,
                goods_id=10001,
            ).one()
            self.assertEqual("测试商品", row.goods_name)
            self.assertIn("真实商品知识", row.extracted_content)
            self.assertIn("1盒", row.specifications)

        merged = self.knowledge.get_product_by_goods_id(self.shop_db_id, 10001)
        self.assertIsNotNone(merged)
        self.assertEqual("obsidian", merged.source)
        self.assertEqual(["obsidian", "sqlite"], merged.sources)
        self.assertEqual("synced", merged.sync_status)
        self.assertEqual(merged.obsidian_id, merged.id)
        notes = self.bridge.product_notes("20001", 10001)
        self.assertEqual(1, len(notes))
        self.assertEqual(merged.sqlite_id, notes[0]["sqlite_id"])
        self.assertIn("真实商品知识", Path(notes[0]["path"]).read_text(encoding="utf-8"))

    def test_incremental_sync_reports_existing_products_as_skipped(self):
        self.knowledge.add_or_update_product(
            self.shop_db_id, 10001, "已存在商品", price="19.90", sold_quantity=10,
        )
        extractor = AsyncMock(return_value="不应调用")
        with patch("database.product_sync.ProductManager", _FakeProductManager), patch.object(
            self.service, "_extract_product_knowledge", extractor
        ):
            progress = asyncio.run(
                self.service.sync_shop(
                    shop_id=20001,
                    shop_db_id=self.shop_db_id,
                    user_id="tester",
                    is_full_sync=False,
                )
            )

        self.assertEqual("completed", progress.phase)
        self.assertEqual(1, progress.platform_total)
        self.assertEqual(1, progress.fetched)
        self.assertEqual(0, progress.scheduled)
        self.assertEqual(1, progress.skipped)
        self.assertEqual(0, progress.total)
        self.assertEqual(0, progress.success)
        self.assertEqual(0, progress.failed)
        extractor.assert_not_awaited()

    def test_product_note_includes_gallery_and_detail_text(self):
        content = ProductSyncService._product_note_content(
            ProductSyncService,
            {
                "goods_id": 10001,
                "goods_name": "测试商品",
                "price": "19.90",
                "sold_quantity": 12,
                "thumb_url": "https://img.pddpic.com/goods/thumb.jpeg",
                "image_urls": [
                    "https://img.pddpic.com/goods/thumb.jpeg",
                    "https://img.pddpic.com/goods/gallery.jpeg",
                ],
            },
            detail={
                "specifications": ["颜色: 白"],
                "detail_text": "适合客服介绍的详情文案",
                "image_urls": ["https://img.pddpic.com/goods/detail.jpeg"],
            },
            extracted_content="卖点：稳固可调节",
        )
        self.assertIn("主图 / 详情图", content)
        self.assertIn("https://img.pddpic.com/goods/gallery.jpeg", content)
        self.assertIn("https://img.pddpic.com/goods/detail.jpeg", content)
        self.assertIn("详情页文案", content)
        self.assertIn("适合客服介绍的详情文案", content)
        self.assertIn("客服知识 / 卖点说明", content)
        self.assertIn("卖点：稳固可调节", content)


if __name__ == "__main__":
    unittest.main()
