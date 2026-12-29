import tempfile
import unittest
from pathlib import Path

from utils.obsidian_bridge import ObsidianBridge, parse_markdown_note


class ObsidianBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.vault = Path(self.temp.name)
        self.bridge = ObsidianBridge(self.vault)

    def tearDown(self):
        self.temp.cleanup()

    def test_crud_uses_stable_string_id_and_no_duplicate_heading(self):
        created = self.bridge.create_note(
            shop_id="10001", shop_name="测试店铺", title="退款政策",
            content="未发货可申请退款。", tags=["售后", "退款"],
        )
        self.assertIsInstance(created["id"], str)
        self.assertEqual(created["content"], "未发货可申请退款。")
        self.assertTrue(Path(created["path"]).exists())

        listed = self.bridge.list_knowledge("10001")
        self.assertEqual([created["id"]], [item["id"] for item in listed])

        updated = self.bridge.update_note(created["id"], title="退款与退货", content="更新后的规则")
        self.assertEqual(created["id"], updated["id"])
        self.assertEqual("更新后的规则", updated["content"])
        text = Path(updated["path"]).read_text(encoding="utf-8")
        self.assertEqual(1, text.count("# 退款与退货"))

        self.assertTrue(self.bridge.delete_note(created["id"]))
        self.assertEqual([], self.bridge.list_knowledge("10001"))

    def test_product_notes_only_return_enabled_matching_goods(self):
        self.bridge.create_note(
            shop_id="10001", title="商品 A", content="A 说明",
            note_type="product", goods_id=88,
        )
        self.bridge.create_note(
            shop_id="10001", title="商品 A 停用", content="旧说明",
            note_type="product", goods_id=88, enabled=False,
        )
        self.bridge.create_note(
            shop_id="10001", title="商品 B", content="B 说明",
            note_type="product", goods_id=99,
        )
        rows = self.bridge.product_notes("10001", 88)
        self.assertEqual(1, len(rows))
        self.assertEqual("商品 A", rows[0]["title"])

    def test_legacy_note_id_is_written_back_on_first_update(self):
        folder = self.vault / "PDD客服" / "10001_测试店铺"
        folder.mkdir(parents=True)
        path = folder / "旧笔记.md"
        path.write_text("---\ntitle: 旧笔记\nshop_id: 10001\ntype: cs\n---\n\n# 旧笔记\n\n旧内容\n", encoding="utf-8")
        legacy = parse_markdown_note(path)
        self.assertTrue(legacy.note_id.startswith("legacy-"))

        updated = self.bridge.update_note(legacy.note_id, content="新内容")
        self.assertEqual(legacy.note_id, updated["id"])
        self.assertIn(f"id: {legacy.note_id}", Path(updated["path"]).read_text(encoding="utf-8"))

    def test_reuses_shop_folder_after_shop_name_changes(self):
        first = self.bridge.create_note(shop_id="10001", shop_name="旧店名", title="A", content="A")
        second = self.bridge.create_note(shop_id="10001", shop_name="新店名", title="B", content="B")
        self.assertEqual(Path(first["path"]).parent, Path(second["path"]).parent)

    def test_rejects_root_path_escape(self):
        with self.assertRaises(ValueError):
            ObsidianBridge(self.vault, root="../outside")


if __name__ == "__main__":
    unittest.main()
