import inspect
import re
import unittest
from pathlib import Path

from database.knowledge_service import KnowledgeService


ROOT = Path(__file__).resolve().parents[1]


class CoexistingRuntimeSourceTests(unittest.TestCase):
    def test_runtime_service_preserves_sqlite_compatibility_and_three_models(self):
        self.assertTrue(hasattr(KnowledgeService, "get_session"))
        source = inspect.getsource(KnowledgeService)
        self.assertIn("ProductKnowledge", source)
        self.assertIn("CustomerServiceKnowledge", source)
        self.assertIn("PlatformKnowledge", source)
        self.assertIn("Base.metadata.create_all", source)
        self.assertNotIn("drop_all", source)

    def test_web_sync_route_is_explicitly_non_destructive(self):
        source = (ROOT / "server" / "app.py").read_text(encoding="utf-8")
        self.assertIn('/api/knowledge/sync-sqlite-to-obsidian', source)
        self.assertIn('"mode": "non_destructive_sync"', source)
        self.assertIn('"sqlite_preserved": True', source)
        self.assertIn('/api/knowledge/migrate-sqlite', source)

    def test_knowledge_sections_use_the_current_naming(self):
        """三类知识分区都在，且旧目录名「平台规格」不得出现在界面文案里。

        原用例还断言 SwiftUI 端与一长串逐字 ``<th>`` 表头序列。SwiftUI 端已归档
        （tag ``archive/swiftui-mac-client``），逐字表头是 UI 细节而非运行时不变量，
        随阶段 2 组件化重写一并移除。这里保留两条真实约束：三类知识的 **type key**
        （运行时契约，不是显示文案）齐全，以及「平台规格」这个历史错名不得回归。

        注：显示文案目前并未完全统一（web 作「商品知识」、PyQt 作「产品知识」），
        属阶段 2 统一 UI 文案的范围，故这里不按显示文案断言。
        """
        clients = {
            "pyqt": (ROOT / "ui" / "Knowledge_ui.py").read_text(encoding="utf-8"),
            "web": "\n".join(
                p.read_text(encoding="utf-8") for p in sorted((ROOT / "web" / "js").glob("*.js"))
            ),
        }
        for client, source in clients.items():
            for key in ("cs", "platform", "product"):
                with self.subTest(client=client, knowledge_type=key):
                    # 可能写成字符串字面量 'product'，也可能是无引号对象键 product:
                    self.assertTrue(
                        re.search(rf"""(['"]){key}\1|\b{key}\s*:""", source),
                        f"{client} 未引用知识类型 {key}",
                    )
            with self.subTest(client=client, rule="平台规则"):
                self.assertTrue("平台规则" in source, f"{client} 缺少「平台规则」分区")
            with self.subTest(client=client, rule="平台规格"):
                self.assertFalse("平台规格" in source, f"{client} 仍在使用历史错名「平台规格」")

    def test_legacy_reader_remains_read_only(self):
        migration_source = (ROOT / "database" / "legacy_knowledge_service.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("CustomerServiceKnowledge", migration_source)
        self.assertIn("ProductKnowledge", migration_source)
        self.assertIn("PlatformKnowledge", migration_source)
        for forbidden in ("session.add(", "session.delete(", "session.commit(", "session.execute("):
            self.assertNotIn(forbidden, migration_source)


if __name__ == "__main__":
    unittest.main()
