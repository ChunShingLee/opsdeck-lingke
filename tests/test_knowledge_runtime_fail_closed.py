import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.db_manager import DatabaseManager
from database.knowledge_service import KnowledgeRuntimeUnavailable, KnowledgeService
from database.models import CustomerServiceKnowledge, PlatformKnowledge, ProductKnowledge
from utils.obsidian_bridge import ObsidianBridge


class _BrokenBridge:
    def setup(self):
        raise OSError("vault unavailable")


class ObsidianOnlyAgentRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        self.database = DatabaseManager(
            str(base / "knowledge.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.database.add_shop("pinduoduo", "10001", "测试店铺", "")
        self.shop_id = int(self.database.get_shop("pinduoduo", "10001")["id"])
        self.service = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=ObsidianBridge(base / "vault", db_manager=self.database),
        )

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def test_runtime_search_excludes_sqlite_only_rows_from_all_three_sections(self):
        with self.database.Session() as session:
            session.add(
                ProductKnowledge(
                    shop_id=self.shop_id,
                    goods_id=70001,
                    goods_name="SQLite 私有商品",
                    extracted_content="SQLITE_ONLY_PRODUCT_SECRET",
                )
            )
            session.add(
                CustomerServiceKnowledge(
                    shop_id=self.shop_id,
                    title="SQLite 私有客服知识",
                    content="SQLITE_ONLY_CS_SECRET",
                    enabled=True,
                )
            )
            session.add(
                PlatformKnowledge(
                    shop_id=None,
                    title="SQLite 私有平台规则",
                    content="SQLITE_ONLY_PLATFORM_SECRET",
                    enabled=True,
                )
            )
            session.commit()

        obsidian_product = self.service.add_or_update_product(
            self.shop_id,
            70002,
            "Obsidian 商品",
            extracted_content="OBSIDIAN_RUNTIME_PRODUCT",
        )
        obsidian_customer = self.service.add_customer_service(
            self.shop_id,
            "Obsidian 客服知识",
            "OBSIDIAN_RUNTIME_CS",
        )
        obsidian_platform = self.service.add_platform_knowledge(
            self.shop_id,
            "Obsidian 平台规则",
            "OBSIDIAN_RUNTIME_PLATFORM",
            scope="global",
        )

        management = self.service.search_knowledge(self.shop_id, query="SQLITE_ONLY")
        self.assertEqual(1, len(management["product_knowledge"]))
        self.assertEqual(1, len(management["customer_service_knowledge"]))
        self.assertEqual(1, len(management["platform_knowledge"]))
        for section in management.values():
            self.assertEqual("sqlite_legacy", section[0].source)

        runtime_sqlite = self.service.search_runtime_knowledge(
            self.shop_id, query="SQLITE_ONLY"
        )
        self.assertEqual([], runtime_sqlite["product_knowledge"])
        self.assertEqual([], runtime_sqlite["customer_service_knowledge"])
        self.assertEqual([], runtime_sqlite["platform_knowledge"])
        self.assertEqual("obsidian", runtime_sqlite["runtime_source"])

        runtime_obsidian = self.service.search_runtime_knowledge(
            self.shop_id, query="OBSIDIAN_RUNTIME"
        )
        self.assertEqual(
            [obsidian_product.obsidian_id],
            [row.obsidian_id for row in runtime_obsidian["product_knowledge"]],
        )
        self.assertEqual(
            [obsidian_customer.obsidian_id],
            [row.obsidian_id for row in runtime_obsidian["customer_service_knowledge"]],
        )
        self.assertEqual(
            [obsidian_platform.obsidian_id],
            [row.obsidian_id for row in runtime_obsidian["platform_knowledge"]],
        )
        for key in (
            "product_knowledge",
            "customer_service_knowledge",
            "platform_knowledge",
        ):
            for row in runtime_obsidian[key]:
                self.assertEqual("obsidian", row.source)
                self.assertIsNotNone(row.obsidian_id)

    def test_vault_unavailable_raises_and_preserves_sqlite_management_rows(self):
        with self.database.Session() as session:
            session.add(
                CustomerServiceKnowledge(
                    shop_id=self.shop_id,
                    title="保留的旧知识",
                    content="MUST_NOT_REACH_AGENT",
                    enabled=True,
                )
            )
            session.commit()

        broken = KnowledgeService(
            database_manager=self.database,
            obsidian_bridge=_BrokenBridge(),
        )
        with self.assertRaisesRegex(KnowledgeRuntimeUnavailable, "禁止使用 SQLite"):
            broken.search_runtime_knowledge(self.shop_id, query="保留")

        management_rows = broken.list_customer_service_by_shop(self.shop_id)
        self.assertEqual(1, len(management_rows))
        self.assertEqual("sqlite_compatibility", management_rows[0].source)
        self.assertEqual("MUST_NOT_REACH_AGENT", management_rows[0].content)
        with self.database.Session() as session:
            persisted = session.get(CustomerServiceKnowledge, management_rows[0].sqlite_id)
            self.assertIsNotNone(persisted)

    def test_agent_tools_report_fail_closed_instead_of_returning_sqlite_content(self):
        from Agent.CustomerAgent.tools.get_product_knowledge import (
            GetProductKnowledgeParams,
            get_product_knowledge,
        )
        from Agent.CustomerAgent.tools.search_customer_service_knowledge import (
            SearchCustomerServiceKnowledgeParams,
            search_customer_service_knowledge,
        )

        class _UnavailableRuntime:
            def get_runtime_product_by_goods_id(self, *_args, **_kwargs):
                raise KnowledgeRuntimeUnavailable("vault unavailable")

            def search_runtime_knowledge(self, *_args, **_kwargs):
                raise KnowledgeRuntimeUnavailable("vault unavailable")

        with patch(
            "database.knowledge_service.KnowledgeService",
            return_value=_UnavailableRuntime(),
        ):
            product_result = get_product_knowledge(
                GetProductKnowledgeParams(goods_id=70001, shop_id=self.shop_id)
            )
            search_result = search_customer_service_knowledge(
                SearchCustomerServiceKnowledgeParams(query="退款", shop_id=self.shop_id)
            )

        for result in (product_result, search_result):
            self.assertIn("已停止知识自动回复", result)
            self.assertNotIn("MUST_NOT_REACH_AGENT", result)


if __name__ == "__main__":
    unittest.main()
