"""Shared agent persona context across auto-reply, workbench, and diagnosis."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.agent_context import (
    apply_persona_to_workbench_suggestion,
    build_agent_capability_hub,
    build_shared_agent_context,
)
from database.agent_governance_service import AgentGovernanceService
from database.db_manager import DatabaseManager
from database.memory_service import AgentMemoryService


class MemoryCredentialStore:
    def new_reference(self):
        return "agent-context-test-ref"

    def put(self, reference, credentials):
        pass

    def get(self, reference):
        raise RuntimeError("not needed")

    def delete(self, reference):
        pass

    def exists(self, reference):
        return False


class _LearningConfig:
    def __init__(self, enabled: bool = True):
        self.values = {"learning.enabled": enabled}

    def get(self, key, default=None):
        return self.values.get(key, default)


class SharedAgentContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.tmp.name) / "agent-context.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        self.manager.init_db()
        self.governance = AgentGovernanceService(
            database_manager=self.manager,
            config_obj=_LearningConfig(True),
        )
        self.memory = AgentMemoryService(database_manager=self.manager)

    def tearDown(self):
        self.manager.engine.dispose()
        self.tmp.cleanup()

    def _seed_persona(self):
        prompt = self.governance.save_prompt_profile(
            {
                "name": "店铺标准客服",
                "role_prompt": "礼貌、先安抚再查单。",
                "tone": "专业温和",
                "response_style": "短句清晰",
                "language_policy": "简体中文",
                "handoff_rules": ["高风险售后转人工"],
                "active": True,
            },
            actor="tester",
        )
        skill = self.governance.save_skill(
            {
                "name": "超时售后安抚",
                "content": "先致歉并说明会优先处理举证与进度同步。",
                "enabled": True,
                "priority": 10,
                "trigger_phrases": ["超时", "售后", "举证"],
            },
            actor="tester",
        )
        memory = self.memory.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "shop-1",
                "title": "超时售后口径",
                "content": "超时售后先致歉，再引导补充聊天记录与快递单号。",
                "enabled": True,
                "priority": 10,
            },
            actor="tester",
        )
        return prompt, skill, memory

    def test_build_shared_agent_context_loads_prompt_skill_memory(self):
        self._seed_persona()
        context = build_shared_agent_context(
            shop_id="shop-1",
            query="售后超时需要举证",
            governance_service=self.governance,
            memory_service=self.memory,
        )
        self.assertEqual("店铺标准客服", (context.get("prompt") or {}).get("name"))
        skill_names = [s.get("name") for s in context.get("skills") or []]
        self.assertIn("超时售后安抚", skill_names)
        memory_titles = [m.get("title") for m in context.get("memories") or []]
        self.assertIn("超时售后口径", memory_titles)
        self.assertIn("Prompt:店铺标准客服", context.get("persona_summary") or "")
        self.assertIn("Skills:", context.get("persona_summary") or "")
        self.assertIn("Memory:", context.get("persona_summary") or "")
        self.assertIn("超时售后安抚", context.get("skills_text") or "")
        self.assertIn("超时售后口径", context.get("memories_text") or "")

    def test_apply_persona_annotates_workbench_draft_without_auto_execute(self):
        self._seed_persona()
        context = build_shared_agent_context(
            shop_id="shop-1",
            query="售后超时",
            governance_service=self.governance,
            memory_service=self.memory,
        )
        suggestion = apply_persona_to_workbench_suggestion(
            {
                "draft_text": "请补充证据。",
                "internal_note": "规则引擎建议。",
                "auto_executable": False,
                "collaboration_tier": "semi_auto",
            },
            context,
        )
        self.assertFalse(suggestion.get("auto_executable"))
        persona = suggestion.get("shared_persona") or {}
        self.assertTrue(persona.get("applied"))
        self.assertIn("超时售后安抚", persona.get("skill_names") or [])
        self.assertIn("超时售后口径", persona.get("memory_titles") or [])
        self.assertTrue(persona.get("skill_sop_injected"))
        self.assertEqual("超时售后安抚", persona.get("top_skill_name"))
        self.assertIn("共用人格基础", suggestion.get("internal_note") or "")
        self.assertIn("二次处理命中 Skill", suggestion.get("internal_note") or "")
        self.assertIn("【命中已发布 Skill SOP】", suggestion.get("draft_text") or "")
        self.assertIn("超时售后安抚", suggestion.get("draft_text") or "")
        self.assertIn("【须遵守的店铺口径/记忆】", suggestion.get("draft_text") or "")
        self.assertIn("超时售后口径", suggestion.get("draft_text") or "")

    def test_build_shared_agent_context_fail_closed(self):
        class BoomGov:
            def runtime_context(self):
                raise RuntimeError("governance down")

        class BoomMem:
            def runtime_memories(self, **_kwargs):
                raise RuntimeError("memory down")

            def format_for_prompt(self, _memories):
                raise RuntimeError("memory format down")

        context = build_shared_agent_context(
            shop_id="shop-1",
            query="anything",
            governance_service=BoomGov(),
            memory_service=BoomMem(),
        )
        self.assertEqual({}, context.get("prompt") or {})
        self.assertEqual([], context.get("skills") or [])
        self.assertEqual([], context.get("memories") or [])
        self.assertEqual("default-rules", context.get("persona_summary"))

        suggestion = apply_persona_to_workbench_suggestion(
            {
                "draft_text": "原始草稿",
                "internal_note": "规则引擎建议。",
                "auto_executable": False,
            },
            context,
        )
        self.assertFalse((suggestion.get("shared_persona") or {}).get("applied"))
        self.assertEqual("原始草稿", suggestion.get("draft_text"))
        self.assertFalse(suggestion.get("auto_executable"))



    def test_build_agent_capability_hub_pipeline_and_safety(self):
        gov = AgentGovernanceService(database_manager=self.manager, config_obj=_LearningConfig())
        mem = AgentMemoryService(database_manager=self.manager)
        gov.save_prompt_profile(
            {
                "name": "店铺标准客服",
                "role_prompt": "你是店铺客服",
                "tone": "专业",
                "active": True,
            },
            actor="owner",
        )
        gov.save_skill(
            {
                "name": "退款核验",
                "content": "先核验订单与物流",
                "enabled": True,
                "trigger_phrases": ["退款"],
            },
            actor="owner",
        )
        gov.create_proposal(
            {
                "proposal_type": "skill",
                "title": "补物流话术",
                "rationale": "多次物流咨询",
                "proposed_content": "物流查询步骤",
            },
            actor="owner",
        )
        mem.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "s1",
                "title": "发货口径",
                "content": "48小时内发货",
                "enabled": False,
            },
            actor="owner",
        )
        class Cfg:
            def get(self, key, default=None):
                return {
                    "agent.backend": "builtin",
                    "agent.hermes_endpoint": "http://127.0.0.1:8642/v1",
                    "agent.hermes_model": "hermes-agent",
                    "agent.hermes_api_key": "",
                    "agent.ops_enhance": True,
                    "learning.enabled": True,
                }.get(key, default)

        hub = build_agent_capability_hub(
            shop_id="s1",
            config_obj=Cfg(),
            governance_service=gov,
            memory_service=mem,
        )
        self.assertEqual("capability_engine", hub.get("role"))
        self.assertTrue(hub["safety"]["proposal_only"])
        self.assertFalse(hub["safety"]["auto_publish"])
        self.assertFalse(hub["safety"]["platform_auto_submit"])
        self.assertEqual(1, hub["learning_pipeline"]["pending_proposals"])
        self.assertEqual(1, hub["learning_pipeline"]["pending_memories"])
        self.assertTrue(hub["shared_persona"]["applied"] or hub["shared_persona"]["prompt_name"])
        self.assertTrue(any(a.get("code") == "review_proposals" for a in hub.get("next_actions") or []))
        self.assertIn("auto_reply", hub["shared_persona"]["surfaces"])
        self.assertEqual("governed_workflow", (hub.get("execution") or {}).get("mode"))
        self.assertFalse((hub.get("execution") or {}).get("auto_executable"))
        self.assertFalse((hub.get("execution") or {}).get("platform_auto_submit"))
        execution = hub.get("execution") or {}
        self.assertTrue(execution.get("hermes_step_assist"))
        self.assertEqual(["verify", "draft", "learn"], execution.get("step_kinds_assisted"))
        self.assertTrue(execution.get("pipeline_summary"))
        workflows = execution.get("workflows") or []
        self.assertTrue(any(w.get("code") == "run_until_human" for w in workflows))
        actions = hub.get("next_actions") or []
        self.assertTrue(any(a.get("code") == "run_until_human" for a in actions))
        self.assertTrue(any(a.get("code") == "hermes_step_assist" for a in actions))
        self.assertTrue(
            any(a.get("code") == "run_workbench_plan" for a in actions)
            or workflows
        )

    def test_build_agent_capability_hub_fail_closed(self):
        class BadGov:
            def list_prompt_profiles(self):
                raise RuntimeError("db down")
            def list_skills(self, enabled_only=False):
                raise RuntimeError("db down")
            def list_proposals(self, status=None):
                raise RuntimeError("db down")
            def list_feedback(self, **kwargs):
                raise RuntimeError("db down")

        class Cfg:
            def get(self, key, default=None):
                return default

        hub = build_agent_capability_hub(
            config_obj=Cfg(),
            governance_service=BadGov(),
            memory_service=None,
        )
        self.assertIn("summary", hub)
        self.assertTrue(hub["safety"]["proposal_only"])
        self.assertEqual(0, hub["learning_pipeline"]["pending_proposals"])



    def test_runtime_hits_recorded_on_shared_context(self):
        """Workbench/plan surfaces should count skill/memory hits without publishing."""
        self._seed_persona()
        context = build_shared_agent_context(
            shop_id="shop-1",
            query="超时售后怎么处理",
            governance_service=self.governance,
            memory_service=self.memory,
            record_hits=True,
            hit_surface="workbench_execution",
        )
        hits = context.get("runtime_hits") or {}
        self.assertTrue(hits.get("recorded"))
        self.assertEqual("workbench_execution", hits.get("surface"))
        self.assertGreaterEqual(int(hits.get("skill_hit_total") or 0), 1)
        self.assertGreaterEqual(int(hits.get("memory_hit_total") or 0), 1)

        skills = self.governance.list_skills()
        skill = next(s for s in skills if s.get("name") == "超时售后安抚")
        self.assertGreaterEqual(int(skill.get("hit_count") or 0), 1)
        self.assertIsNotNone(skill.get("last_hit_at"))

        memories = self.memory.list_memories(shop_id="shop-1")
        mem = next(m for m in memories if m.get("title") == "超时售后口径")
        self.assertGreaterEqual(int(mem.get("hit_count") or 0), 1)

        hub = build_agent_capability_hub(
            shop_id="shop-1",
            governance_service=self.governance,
            memory_service=self.memory,
            config_obj=_LearningConfig(True),
        )
        evo = hub.get("evolution_feedback") or {}
        self.assertGreaterEqual(int(evo.get("skill_hit_total") or 0), 1)
        self.assertTrue(hub.get("execution", {}).get("runtime_hit_tracking"))
        top = evo.get("top_skill_hits") or []
        self.assertTrue(any(s.get("name") == "超时售后安抚" for s in top))



if __name__ == "__main__":
    unittest.main()
