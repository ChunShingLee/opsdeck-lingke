import tempfile
import unittest
from pathlib import Path

from sqlalchemy import func, select

from database.db_manager import DatabaseManager
from database.knowledge_service import KnowledgeRuntimeUnavailable, KnowledgeService
from database.models import CustomerServiceKnowledge, PlatformKnowledge, ProductKnowledge
from utils.obsidian_bridge import ObsidianBridge


class _BrokenBridge:
    def setup(self):
        raise OSError("vault unavailable")


class ObsidianPrimaryKnowledgeServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.database = DatabaseManager(
            str(base / "knowledge.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.database.add_shop("pinduoduo", "10001", "测试店铺", "")
        self.database.add_shop("pinduoduo", "10002", "第二店铺", "")
        self.shop_id = int(self.database.get_shop("pinduoduo", "10001")["id"])
        self.other_shop_id = int(self.database.get_shop("pinduoduo", "10002")["id"])
        self.bridge = ObsidianBridge(base / "vault", db_manager=self.database)
        self.service = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=self.bridge,
        )

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def test_customer_crud_writes_obsidian_then_refreshes_sqlite_projection(self):
        self.assertTrue(callable(self.service.get_session))

        created = self.service.add_customer_service(
            self.shop_id,
            "退款政策",
            "未发货可申请退款。",
            tags="售后,退款",
        )
        self.assertEqual(created.obsidian_id, created.id)
        self.assertEqual("obsidian", created.source)
        self.assertEqual(["obsidian", "sqlite"], created.sources)
        self.assertEqual("synced", created.sync_status)
        self.assertTrue(Path(created.path).exists())

        with self.database.Session() as session:
            sqlite_row = session.get(CustomerServiceKnowledge, created.sqlite_id)
            self.assertIsNotNone(sqlite_row)
            self.assertEqual("未发货可申请退款。", sqlite_row.content)

        note = self.bridge.get_note(created.obsidian_id or created.id)
        self.assertIsNotNone(note)
        self.assertEqual(created.sqlite_id, note.sqlite_id)
        self.assertEqual("10001", note.shop_id)

        updated = self.service.update_customer_service(
            created.id,
            title="退款与退货",
            content="更新后的售后规则。",
            tags="售后,退货",
            enabled=False,
        )
        self.assertIsNotNone(updated)
        self.assertFalse(updated.enabled)
        self.assertEqual([], self.service.list_customer_service_by_shop(self.shop_id))
        self.assertEqual(
            [created.sqlite_id],
            [row.sqlite_id for row in self.service.list_customer_service_with_disabled(self.shop_id)],
        )
        self.assertIn("更新后的售后规则", Path(updated.path).read_text(encoding="utf-8"))

        self.assertTrue(self.service.delete_customer_service(created.id))
        with self.database.Session() as session:
            self.assertIsNone(session.get(CustomerServiceKnowledge, created.sqlite_id))
        self.assertIsNone(self.bridge.get_note(created.obsidian_id or created.id))

    def test_product_crud_uses_obsidian_identity_and_keeps_sqlite_projection(self):
        first = self.service.add_or_update_product(
            self.shop_id,
            88001,
            "测试商品 A",
            price="19.90",
            price_min=1990,
            price_max=2590,
            sold_quantity=12,
            specifications='{"规格":"1盒"}',
            extracted_content="初始客服知识。",
        )
        self.assertEqual(first.obsidian_id, first.id)
        self.assertEqual("obsidian", first.source)
        self.assertEqual(["obsidian", "sqlite"], first.sources)
        self.assertEqual("synced", first.sync_status)
        self.assertEqual(88001, first.goods_id)

        with self.database.Session() as session:
            sqlite_row = session.get(ProductKnowledge, first.sqlite_id)
            self.assertEqual("测试商品 A", sqlite_row.goods_name)
            self.assertEqual("初始客服知识。", sqlite_row.extracted_content)

        updated = self.service.update_product(
            first.id,
            goods_name="测试商品 A 新版",
            extracted_content="更新后的客服知识。",
        )
        self.assertIsNotNone(updated)
        self.assertEqual(first.sqlite_id, updated.sqlite_id)
        self.assertEqual("测试商品 A 新版", updated.goods_name)
        self.assertIn("更新后的客服知识", Path(updated.path).read_text(encoding="utf-8"))

        second = self.service.add_or_update_product(
            self.shop_id,
            88002,
            "测试商品 B",
            extracted_content="第二件商品。",
        )
        self.assertTrue(self.service.delete_product(second.id))
        self.assertEqual(1, self.service.count_products_by_shop(self.shop_id))
        self.assertEqual(1, self.service.clear_products_by_shop(self.shop_id))
        self.assertEqual([], self.service.list_products_by_shop(self.shop_id))
        with self.database.Session() as session:
            count = session.scalar(
                select(func.count()).select_from(ProductKnowledge).where(
                    ProductKnowledge.shop_id == self.shop_id
                )
            )
            self.assertEqual(0, count)

    def test_three_sections_scope_search_and_obsidian_override(self):
        global_rule = self.service.add_platform_knowledge(
            self.shop_id,
            "平台统一规则",
            "统一关键词：全平台发货时效。",
            tags="平台,时效",
            scope="global",
        )
        shop_rule = self.service.add_platform_knowledge(
            self.shop_id,
            "本店特殊规则",
            "本店活动期间的特殊说明。",
            scope="shop",
        )
        product = self.service.add_or_update_product(
            self.shop_id,
            99001,
            "统一关键词商品",
            extracted_content="统一关键词产品知识。",
        )
        customer = self.service.add_customer_service(
            self.shop_id,
            "统一关键词客服问答",
            "统一关键词客服知识。",
        )

        first_shop_rules = self.service.list_platform_knowledge(self.shop_id)
        other_shop_rules = self.service.list_platform_knowledge(self.other_shop_id)
        self.assertEqual(
            {global_rule.sqlite_id, shop_rule.sqlite_id},
            {row.sqlite_id for row in first_shop_rules},
        )
        self.assertEqual([global_rule.sqlite_id], [row.sqlite_id for row in other_shop_rules])
        self.assertEqual("global", global_rule.scope)
        self.assertEqual("shop", shop_rule.scope)

        result = self.service.search_knowledge(self.shop_id, query="统一关键词")
        self.assertEqual([global_rule.sqlite_id], [row.sqlite_id for row in result["platform_knowledge"]])
        self.assertEqual([product.sqlite_id], [row.sqlite_id for row in result["product_knowledge"]])
        self.assertEqual([customer.sqlite_id], [row.sqlite_id for row in result["customer_service_knowledge"]])

        self.bridge.update_note(
            customer.obsidian_id or customer.id,
            content="用户在 Obsidian 审核后的客服内容。",
        )
        merged = self.service.list_customer_service_by_shop(self.shop_id)
        matched = [row for row in merged if row.sqlite_id == customer.sqlite_id]
        self.assertEqual(1, len(matched), "SQLite 与 Obsidian 的同一条记录不应重复")
        self.assertEqual("用户在 Obsidian 审核后的客服内容。", matched[0].content)
        self.assertEqual("obsidian", matched[0].source)
        self.assertEqual(["obsidian", "sqlite"], matched[0].sources)

        with self.database.Session() as session:
            sqlite_row = session.get(CustomerServiceKnowledge, customer.sqlite_id)
            self.assertEqual("统一关键词客服知识。", sqlite_row.content)
            self.assertEqual(2, session.scalar(select(func.count()).select_from(PlatformKnowledge)))

    def test_obsidian_failure_queues_sqlite_pending_write_without_runtime_fallback(self):
        service = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=_BrokenBridge(),
        )
        created = service.add_customer_service(
            self.shop_id,
            "降级测试",
            "即使 Obsidian 不可用也必须保存。",
        )
        self.assertEqual("sqlite_pending", created.source)
        self.assertEqual(["sqlite"], created.sources)
        self.assertEqual("offline_pending", created.sync_status)
        self.assertIn("vault unavailable", created.fallback_reason)
        status = service.storage_status()
        self.assertEqual("unavailable", status["runtime_source"])
        self.assertTrue(status["runtime_degraded"])
        self.assertFalse(status["sqlite_runtime_allowed"])
        self.assertIsNone(status["fallback"])
        with self.assertRaises(KnowledgeRuntimeUnavailable):
            service.search_runtime_knowledge(self.shop_id, query="降级测试")

        management_rows = service.list_customer_service_with_disabled(self.shop_id)
        pending = next(row for row in management_rows if row.sqlite_id == created.sqlite_id)
        self.assertEqual("sqlite_compatibility", pending.source)
        self.assertFalse(
            self.service._record_dict(pending)["runtime_usable"],
            "Vault 不可用时 SQLite 待同步正文只能出现在管理视图",
        )

        with self.database.Session() as session:
            sqlite_row = session.get(CustomerServiceKnowledge, created.sqlite_id)
            self.assertEqual("即使 Obsidian 不可用也必须保存。", sqlite_row.content)

    def test_delete_is_blocked_when_vault_is_unavailable_and_sqlite_is_preserved(self):
        created = self.service.add_customer_service(
            self.shop_id,
            "删除保护测试",
            "Vault 不可用时不能只删除 SQLite 副本。",
        )
        service = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=_BrokenBridge(),
        )

        with self.assertRaisesRegex(ValueError, "已阻止删除"):
            service.delete_customer_service(created.sqlite_id)

        with self.database.Session() as session:
            sqlite_row = session.get(CustomerServiceKnowledge, created.sqlite_id)
            self.assertIsNotNone(sqlite_row)
            self.assertEqual("删除保护测试", sqlite_row.title)


if __name__ == "__main__":
    unittest.main()
