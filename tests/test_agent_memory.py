"""Layered agent memory + skill relevance ranking tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from Agent.CustomerAgent.custom.message_builder import MessageBuilder
from database.db_manager import DatabaseManager
from database.memory_service import AgentMemoryService


class AgentMemoryAndSkillRelevanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(
            str(Path(self.tmp.name) / "memory.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.memory = AgentMemoryService(database_manager=self.db)

    def tearDown(self):
        self.db.engine.dispose()
        self.tmp.cleanup()

    def test_runtime_only_injects_enabled_scoped_memories(self):
        self.memory.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "shop-a",
                "title": "发货口径",
                "content": "默认 48 小时内发货，偏远地区除外。",
                "enabled": True,
                "priority": 10,
            },
            actor="owner",
        )
        self.memory.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "shop-a",
                "title": "未启用",
                "content": "这条不能出现在运行时。",
                "enabled": False,
            },
            actor="owner",
        )
        self.memory.save_memory(
            {
                "memory_type": "buyer_profile",
                "shop_id": "shop-a",
                "buyer_uid": "buyer-1",
                "title": "敏感买家",
                "content": "曾投诉物流，回复需更谨慎。",
                "enabled": True,
                "priority": 20,
            },
            actor="owner",
        )
        self.memory.save_memory(
            {
                "memory_type": "env_fact",
                "title": "全局事实",
                "content": "工作时间 9-23 点。",
                "enabled": True,
                "priority": 5,
            },
            actor="owner",
        )

        runtime = self.memory.runtime_memories(shop_id="shop-a", buyer_uid="buyer-1")
        titles = {row["title"] for row in runtime}
        self.assertIn("发货口径", titles)
        self.assertIn("敏感买家", titles)
        self.assertIn("全局事实", titles)
        self.assertNotIn("未启用", titles)

        other_buyer = self.memory.runtime_memories(shop_id="shop-a", buyer_uid="buyer-x")
        other_titles = {row["title"] for row in other_buyer}
        self.assertIn("发货口径", other_titles)
        self.assertNotIn("敏感买家", other_titles)

        prompt = self.memory.format_for_prompt(runtime)
        self.assertIn("分层记忆", prompt)
        self.assertIn("发货口径", prompt)

    def test_learning_candidate_memory_is_disabled(self):
        row = self.memory.upsert_from_correction(
            shop_id="shop-1",
            buyer_uid="b1",
            title="纠正候选",
            content="推荐写法：先查物流再回复",
            actor="owner",
            enabled=False,
        )
        self.assertIsNotNone(row)
        self.assertFalse(row["enabled"])
        runtime = self.memory.runtime_memories(shop_id="shop-1", buyer_uid="b1")
        self.assertEqual([], runtime)

    def test_skill_trigger_ranking_prefers_matching_skill(self):
        shipping = {
            "id": 1,
            "name": "发货时效",
            "content": "先查订单再给时效",
            "enabled": True,
            "priority": 50,
            "trigger_phrases": ["什么时候发货", "发货"],
            "scope": "物流",
        }
        refund = {
            "id": 2,
            "name": "退款流程",
            "content": "核对售后状态后回复",
            "enabled": True,
            "priority": 10,
            "trigger_phrases": ["退款", "退货"],
            "scope": "售后",
        }
        generic = {
            "id": 3,
            "name": "通用礼貌",
            "content": "保持礼貌",
            "enabled": True,
            "priority": 5,
            "trigger_phrases": [],
            "scope": "global",
        }
        ranked = MessageBuilder.select_relevant_skills(
            [shipping, refund, generic],
            query="亲，什么时候发货呀？",
            limit=2,
        )
        names = [s["name"] for s in ranked]
        self.assertEqual("发货时效", names[0])
        # top-priority always-include may also appear
        self.assertIn("发货时效", names)

        builder = MessageBuilder(role_prompt="你是测试客服。", skills=[shipping, refund, generic])
        messages = builder.build_messages("什么时候发货", history=[], dependencies={
            "shop_id": "s1", "user_id": "u1", "recipient_uid": "b1",
            "shop_name": "测店", "channel_type": "pinduoduo", "product_list": "无",
        })
        system = messages[0]["content"]
        self.assertIn("发货时效", system)
        self.assertIn("本轮优先命中的客服 Skills", system)
        # Unrelated refund skill content should not be required when limit tight;
        # still may appear via always-include; ensure matching skill present first.
        pos_ship = system.find("发货时效")
        pos_refund = system.find("退款流程")
        if pos_refund != -1:
            self.assertLess(pos_ship, pos_refund)

    def test_message_builder_injects_enabled_memory_fail_closed(self):
        self.memory.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "99",
                "title": "退货口径",
                "content": "7 天无理由，签收后起算。",
                "enabled": True,
            },
            actor="owner",
        )
        builder = MessageBuilder(role_prompt="你是测试客服。", skills=[])
        with patch("database.memory_service.AgentMemoryService", return_value=self.memory):
            messages = builder.build_messages(
                "能退吗",
                history=[],
                dependencies={
                    "shop_id": 99,
                    "user_id": "acc",
                    "recipient_uid": "buyer",
                    "shop_name": "测店",
                    "channel_type": "pinduoduo",
                    "product_list": "无",
                },
            )
        self.assertIn("退货口径", messages[0]["content"])
        self.assertIn("分层记忆", messages[0]["content"])

    def test_workbench_confirm_learning_helper_creates_pending_proposal(self):
        from config import config as app_config
        from database.agent_governance_service import AgentGovernanceService
        from server import app as server_app

        config = SimpleNamespace(
            get=lambda key, default=None: True if key == "learning.enabled" else app_config.get(key, default)
        )
        governance = AgentGovernanceService(database_manager=self.db, config_obj=config)
        with patch("database.agent_governance_service.AgentGovernanceService", return_value=governance), patch(
            "database.memory_service.AgentMemoryService", return_value=self.memory
        ):
            result = server_app._record_workbench_confirm_learning(
                shop_id="shop-9",
                resource_type="after_sales",
                external_id="as-1",
                item={
                    "title": "仅退款",
                    "draft_text": "已核实未签收，同意仅退款并保留凭证。",
                    "ai_suggestion": {"draft_text": "建议核实签收状态后处理", "category": "售后"},
                    "collaboration_tier": "semi_auto",
                    "workflow_status": "awaiting_official",
                },
                actor="owner",
            )
        self.assertIsNotNone(result.get("feedback_id"))
        self.assertIsNotNone(result.get("proposal_id"))
        self.assertEqual("pending_review", result.get("proposal_status"))
        self.assertIsNotNone(result.get("memory_id"))
        proposals = governance.list_proposals(status="pending_review")
        self.assertTrue(any(p["id"] == result["proposal_id"] for p in proposals))
        # Memory candidate disabled
        mem = self.memory.list_memories(shop_id="shop-9")
        self.assertTrue(any(m["id"] == result["memory_id"] and not m["enabled"] for m in mem))

    def test_workbench_result_learning_helper_creates_pending_proposal(self):
        from config import config as app_config
        from database.agent_governance_service import AgentGovernanceService
        from server import app as server_app

        config = SimpleNamespace(
            get=lambda key, default=None: True if key == "learning.enabled" else app_config.get(key, default)
        )
        governance = AgentGovernanceService(database_manager=self.db, config_obj=config)
        with patch("database.agent_governance_service.AgentGovernanceService", return_value=governance), patch(
            "database.memory_service.AgentMemoryService", return_value=self.memory
        ):
            result = server_app._record_workbench_result_learning(
                shop_id="shop-9",
                resource_type="after_sales",
                external_id="as-2",
                item={
                    "title": "仅退款",
                    "draft_text": "已核实未签收，同意仅退款并保留凭证。",
                    "ai_suggestion": {"draft_text": "建议核实签收状态后处理", "category": "售后"},
                    "collaboration_tier": "semi_auto",
                    "workflow_status": "official_submitted",
                    "result_note": "已在官方同意退款",
                },
                workflow_status="official_submitted",
                result_note="已在官方同意退款",
                actor="owner",
            )
        self.assertIsNotNone(result.get("feedback_id"))
        self.assertIsNotNone(result.get("proposal_id"))
        self.assertEqual("pending_review", result.get("proposal_status"))
        self.assertIsNotNone(result.get("memory_id"))
        proposals = governance.list_proposals(status="pending_review")
        self.assertTrue(any(p["id"] == result["proposal_id"] for p in proposals))
        mem = self.memory.list_memories(shop_id="shop-9")
        self.assertTrue(any(m["id"] == result["memory_id"] and not m["enabled"] for m in mem))
        self.assertTrue(
            any(
                p["id"] == result["proposal_id"]
                and "结果回填" in (p.get("title") or "")
                for p in proposals
            )
        )

    def test_workbench_result_learning_skips_when_no_draft_or_note(self):
        from server import app as server_app

        result = server_app._record_workbench_result_learning(
            shop_id="shop-9",
            resource_type="ticket",
            external_id="t-empty",
            item={"title": "空", "draft_text": "", "result_note": ""},
            workflow_status="closed",
            result_note="",
            actor="owner",
        )
        self.assertEqual({}, result)


if __name__ == "__main__":
    unittest.main()
