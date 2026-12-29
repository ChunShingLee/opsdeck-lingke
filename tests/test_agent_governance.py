import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select, text

from Agent.CustomerAgent.custom.message_builder import MessageBuilder
from config import AgentRuntimeConfig, LearningConfig
from database.agent_governance_service import AgentGovernanceService
from database.db_manager import DatabaseManager
from database.models import AgentConfigVersion


class _Config:
    def __init__(self, vault_path: str | None = None):
        self.values = {
            "prompt.role_prompt": "你是兼容 Prompt。",
            "prompt.tone": "专业",
            "prompt.response_style": "简洁",
            "prompt.language_policy": "默认简体中文",
            "prompt.few_shot_examples": ["买家：什么时候发货？ 客服：我先为您核对订单状态。"],
            "prompt.instructions": ["只回答已知内容"],
            "prompt.forbidden_topics": ["不得编造"],
            "prompt.handoff_rules": ["高风险转人工"],
            "learning.enabled": True,
        }
        if vault_path:
            self.values["obsidian"] = {
                "enabled": True,
                "vault_path": vault_path,
                "root": "PDD客服",
            }
            self.values["obsidian.enabled"] = True
            self.values["obsidian.vault_path"] = vault_path
            self.values["obsidian.root"] = "PDD客服"

    def get(self, key, default=None):
        return self.values.get(key, default)


class AgentGovernanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = DatabaseManager(
            str(Path(self.temp.name) / "agent-governance.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.service = AgentGovernanceService(
            database_manager=self.database,
            config_obj=_Config(),
        )

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def test_learning_safety_locks_and_default_backend_are_hard_invariants(self):
        self.assertEqual("builtin", AgentRuntimeConfig().backend)
        self.assertTrue(LearningConfig().proposal_only)
        self.assertFalse(LearningConfig().auto_publish)
        with self.assertRaises(ValidationError):
            LearningConfig(proposal_only=False)
        with self.assertRaises(ValidationError):
            LearningConfig(auto_publish=True)

    def test_prompt_and_skill_updates_create_version_snapshots(self):
        prompt = self.service.save_prompt_profile(
            {
                "name": "售前客服 Prompt",
                "role_prompt": "你是售前客服。",
                "tone": "亲切",
                "language_policy": "优先简体中文，保留商品专有名词",
                "few_shot_examples": ["买家：能退吗？ 客服：我先核对订单状态和平台规则。"],
                "instructions": ["优先查询产品知识"],
                "active": True,
            },
            actor="owner",
        )
        updated_prompt = self.service.save_prompt_profile(
            {"tone": "专业、亲切", "response_style": "两句话内回答"},
            actor="owner",
            profile_id=prompt["id"],
        )
        self.assertEqual(2, updated_prompt["version"])
        self.assertEqual("优先简体中文，保留商品专有名词", updated_prompt["language_policy"])
        self.assertEqual(1, len(updated_prompt["few_shot_examples"]))

        skill = self.service.save_skill(
            {
                "name": "退款澄清",
                "description": "退款问题先核对订单状态",
                "content": "先询问订单是否发货，再依据平台规则回答。",
                "trigger_phrases": ["退款", "退货"],
                "required_tools": ["search_customer_service_knowledge"],
                "success_criteria": ["已核对订单状态", "回答有平台规则依据"],
                "priority": 20,
                "scope": "售后",
                "enabled": True,
            },
            actor="owner",
        )
        updated_skill = self.service.save_skill(
            {"content": "先核对订单和发货状态，不确定时转人工。"},
            actor="owner",
            skill_id=skill["id"],
        )
        disabled_skill = self.service.set_skill_enabled(
            skill["id"], False, actor="owner"
        )
        self.assertEqual(2, updated_skill["version"])
        self.assertEqual(["退款", "退货"], updated_skill["trigger_phrases"])
        self.assertEqual(["search_customer_service_knowledge"], updated_skill["required_tools"])
        self.assertEqual(20, updated_skill["priority"])
        self.assertEqual("售后", updated_skill["scope"])
        self.assertEqual(3, disabled_skill["version"])

        with self.database.Session() as session:
            snapshots = list(
                session.scalars(
                    select(AgentConfigVersion).order_by(AgentConfigVersion.id)
                )
            )
        self.assertEqual(
            [("prompt", 1), ("skill", 1), ("skill", 2)],
            [(row.config_type, row.version) for row in snapshots],
        )

    def test_runtime_and_message_builder_only_include_enabled_skills(self):
        enabled = self.service.save_skill(
            {
                "name": "启用 Skill",
                "content": "这是可进入运行时的已审核内容。",
                "trigger_phrases": ["什么时候发货"],
                "required_tools": ["search_customer_service_knowledge"],
                "success_criteria": ["引用有效平台规则"],
                "priority": 10,
                "scope": "物流售后",
                "enabled": True,
            },
            actor="owner",
        )
        disabled = self.service.save_skill(
            {"name": "停用 Skill", "content": "这段内容不能进入生产 Prompt。", "enabled": False},
            actor="owner",
        )

        runtime = self.service.runtime_context()
        self.assertEqual([enabled["id"]], [row["id"] for row in runtime["skills"]])
        self.assertNotIn(disabled["id"], [row["id"] for row in runtime["skills"]])
        self.assertTrue(runtime["learning"]["proposal_only"])
        self.assertFalse(runtime["learning"]["auto_publish"])

        builder = MessageBuilder(
            role_prompt="你是测试客服。",
            language_policy="只使用简体中文和店铺审核术语。",
            few_shot_examples=["买家：何时发货？ 客服：我先为您核对订单和平台时效。"],
            skills=[enabled, disabled],
        )
        self.assertIn("语言与术语策略", builder.system_prompt)
        self.assertIn("人工审核的回复示例", builder.system_prompt)
        self.assertIn("启用 Skill", builder.system_prompt)
        self.assertIn("物流售后", builder.system_prompt)
        self.assertIn("优先级: 10", builder.system_prompt)
        self.assertIn("什么时候发货", builder.system_prompt)
        self.assertIn("search_customer_service_knowledge", builder.system_prompt)
        self.assertIn("引用有效平台规则", builder.system_prompt)
        self.assertIn("不会授予权限", builder.system_prompt)
        self.assertNotIn("停用 Skill", builder.system_prompt)
        self.assertNotIn("这段内容不能进入生产 Prompt", builder.system_prompt)

    def test_skill_priority_validation(self):
        with self.assertRaisesRegex(ValueError, "0 到 1000"):
            self.service.save_skill(
                {"name": "无效优先级", "content": "测试", "priority": 1001},
                actor="owner",
            )

    def test_additive_governance_migration_preserves_legacy_tables(self):
        path = Path(self.temp.name) / "legacy-governance.db"
        engine = create_engine(f"sqlite:///{path}")
        with engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE prompt_profiles (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(120) NOT NULL UNIQUE,
                    description TEXT,
                    role_prompt TEXT,
                    tone VARCHAR(120),
                    instructions TEXT,
                    forbidden_topics TEXT,
                    handoff_rules TEXT,
                    active BOOLEAN NOT NULL DEFAULT 0,
                    version INTEGER NOT NULL DEFAULT 1,
                    created_by VARCHAR(80),
                    created_at DATETIME,
                    updated_at DATETIME
                )
            """))
            connection.execute(text("""
                CREATE TABLE agent_skills (
                    id INTEGER PRIMARY KEY,
                    name VARCHAR(120) NOT NULL UNIQUE,
                    description TEXT,
                    content TEXT NOT NULL,
                    enabled BOOLEAN NOT NULL DEFAULT 1,
                    risk_level VARCHAR(20) NOT NULL DEFAULT 'low',
                    source VARCHAR(40) NOT NULL DEFAULT 'local',
                    version INTEGER NOT NULL DEFAULT 1,
                    created_by VARCHAR(80),
                    created_at DATETIME,
                    updated_at DATETIME
                )
            """))
            connection.execute(text(
                "INSERT INTO prompt_profiles (id, name, role_prompt) "
                "VALUES (1, '旧 Prompt', '保留旧内容')"
            ))
            connection.execute(text(
                "INSERT INTO agent_skills (id, name, content) "
                "VALUES (1, '旧 Skill', '保留旧技能')"
            ))
        engine.dispose()

        migrated = DatabaseManager(
            str(path), credential_store=object(), migrate_legacy_credentials=False
        )
        try:
            inspector = inspect(migrated.engine)
            prompt_columns = {column["name"] for column in inspector.get_columns("prompt_profiles")}
            skill_columns = {column["name"] for column in inspector.get_columns("agent_skills")}
            self.assertTrue({"response_style", "language_policy", "few_shot_examples"} <= prompt_columns)
            self.assertTrue({
                "trigger_phrases", "required_tools", "success_criteria", "priority", "scope"
            } <= skill_columns)
            with migrated.engine.connect() as connection:
                self.assertEqual(
                    "保留旧内容",
                    connection.scalar(text("SELECT role_prompt FROM prompt_profiles WHERE id = 1")),
                )
                self.assertEqual(
                    "保留旧技能",
                    connection.scalar(text("SELECT content FROM agent_skills WHERE id = 1")),
                )
        finally:
            migrated.engine.dispose()

    def test_feedback_to_hermes_proposal_is_pending_review_only(self):
        feedback = self.service.add_feedback(
            {
                "shop_id": "shop-1",
                "feedback_type": "manual_correction",
                "original_reply": "可以无条件退款。",
                "corrected_reply": "需先核对订单状态并按平台规则处理。",
                "metadata": {"note": "运营复盘"},
            },
            actor="owner",
        )

        class FakeHermes:
            def __init__(self):
                self.calls = []

            def generate_proposal(self, **kwargs):
                self.calls.append(kwargs)
                return {
                    "title": "退款核验 Skill",
                    "rationale": "来自人工纠正反馈",
                    "current_content": "",
                    "proposed_content": json.dumps(
                        {
                            "name": "退款核验 Skill",
                            "content": "回复退款问题前先核对订单状态并查询平台规则。",
                            "enabled": False,
                        },
                        ensure_ascii=False,
                    ),
                }

        hermes = FakeHermes()
        proposal = self.service.generate_proposal_from_feedback(
            {
                "proposal_type": "skill",
                "feedback_ids": [feedback["id"]],
                "instructions": "生成一个低风险客服 Skill",
            },
            actor="owner",
            generator=hermes,
        )
        self.assertEqual("pending_review", proposal["status"])
        self.assertEqual("hermes:owner", proposal["created_by"])
        self.assertEqual(feedback["id"], proposal["evidence"][0]["feedback_id"])
        self.assertEqual([], self.service.list_skills())
        self.assertEqual([feedback["id"]], [row["id"] for row in self.service.list_feedback()])
        self.assertEqual("skill", hermes.calls[0]["proposal_type"])

    def test_feedback_requires_content_and_learning_enabled(self):
        with self.assertRaisesRegex(ValueError, "至少需要"):
            self.service.add_feedback({}, actor="owner")
        self.service.config.values["learning.enabled"] = False
        with self.assertRaisesRegex(ValueError, "安全学习已停用"):
            self.service.add_feedback({"corrected_reply": "纠正"}, actor="owner")

    def test_proposals_require_review_and_knowledge_publishes_disabled_draft(self):
        prompt_proposal = self.service.create_proposal(
            {
                "proposal_type": "prompt",
                "title": "售后 Prompt 候选",
                "rationale": "来自人工纠正反馈",
                "proposed_content": json.dumps(
                    {
                        "name": "售后 Prompt 候选",
                        "role_prompt": "你是售后客服。",
                        "active": False,
                    },
                    ensure_ascii=False,
                ),
            },
            actor="hermes-observer",
        )
        with self.assertRaisesRegex(ValueError, "必须先审核通过"):
            self.service.publish_proposal(prompt_proposal["id"], actor="owner")

        approved = self.service.review_proposal(
            prompt_proposal["id"],
            approve=True,
            actor="owner",
            note="证据充分，允许显式发布",
        )
        self.assertEqual("approved", approved["status"])
        published = self.service.publish_proposal(prompt_proposal["id"], actor="owner")
        self.assertEqual("published", published["status"])
        self.assertEqual("售后 Prompt 候选", published["published_resource"]["name"])

        self.database.add_shop("pinduoduo", "shop-1", "测试店", "")
        vault_root = Path(self.temp.name) / "vault"
        (vault_root / "PDD客服").mkdir(parents=True, exist_ok=True)
        self.service.config.values["obsidian"] = {
            "enabled": True,
            "vault_path": str(vault_root),
            "root": "PDD客服",
        }
        self.service.config.values["obsidian.enabled"] = True
        self.service.config.values["obsidian.vault_path"] = str(vault_root)
        self.service.config.values["obsidian.root"] = "PDD客服"

        knowledge_proposal = self.service.create_proposal(
            {
                "proposal_type": "knowledge",
                "title": "售后退款话术建议",
                "proposed_content": "先核对订单状态与物流信息，再说明退款规则。",
                "evidence": [
                    {
                        "source": "corpus_ingest",
                        "shop_id": "shop-1",
                        "knowledge_type": "cs",
                        "enabled_on_publish": False,
                        "tags": ["售后", "退款"],
                    }
                ],
            },
            actor="hermes-observer",
        )
        self.service.review_proposal(
            knowledge_proposal["id"], approve=True, actor="owner"
        )
        published = self.service.publish_proposal(knowledge_proposal["id"], actor="owner")
        self.assertEqual("published", published["status"])
        resource = published.get("published_resource") or {}
        self.assertFalse(bool(resource.get("enabled")))
        self.assertIn("售后退款", resource.get("title") or resource.get("name") or "")
        self.assertIsNotNone(resource.get("id"))
        self.assertEqual(str(resource.get("id")), str(published.get("target_resource_id") or ""))
        summary = published.get("published_resource_summary") or {}
        self.assertEqual(summary.get("type"), "knowledge")
        self.assertEqual(str(summary.get("id")), str(resource.get("id")))
        self.assertEqual(str(summary.get("shop_id") or ""), "shop-1")
        self.assertIn(summary.get("knowledge_type"), {"cs", "knowledge", None, "cs"})
        # re-list proposal should still expose shop for deep-link
        listed = next(x for x in self.service.list_proposals() if x["id"] == knowledge_proposal["id"])
        self.assertEqual(str(listed.get("target_resource_id") or ""), str(resource.get("id")))
        self.assertEqual(str(listed.get("shop_id") or ""), "shop-1")

        platform_proposal = self.service.create_proposal(
            {
                "proposal_type": "platform_rule",
                "title": "平台发货规则建议",
                "proposed_content": "建议更新发货时效说明。",
                "evidence": [{"shop_id": "shop-1", "knowledge_type": "platform", "enabled_on_publish": False}],
            },
            actor="hermes-observer",
        )
        self.service.review_proposal(platform_proposal["id"], approve=True, actor="owner")
        platform_published = self.service.publish_proposal(platform_proposal["id"], actor="owner")
        self.assertEqual("published", platform_published["status"])
        platform_resource = platform_published.get("published_resource") or {}
        self.assertFalse(bool(platform_resource.get("enabled", True)))
        self.assertEqual(str(platform_resource.get("id") or ""), str(platform_published.get("target_resource_id") or ""))
        platform_summary = platform_published.get("published_resource_summary") or {}
        self.assertEqual(platform_summary.get("type"), "platform_rule")
        self.assertEqual(str(platform_summary.get("shop_id") or ""), "shop-1")

        missing_shop = self.service.create_proposal(
            {
                "proposal_type": "knowledge",
                "title": "缺少店铺的知识提案",
                "proposed_content": "不应发布",
                "evidence": [],
            },
            actor="hermes-observer",
        )
        self.service.review_proposal(missing_shop["id"], approve=True, actor="owner")
        with self.assertRaisesRegex(ValueError, "shop_id"):
            self.service.publish_proposal(missing_shop["id"], actor="owner")

    def test_publish_skill_merges_evidence_trigger_phrases(self):
        proposal = self.service.create_proposal(
            {
                "proposal_type": "skill",
                "title": "超时售后安抚",
                "rationale": "工作台沉淀",
                "proposed_content": "先致歉再补物流凭证，禁止自动提交平台。",
                "evidence": [
                    {
                        "source": "workbench",
                        "kind": "workbench_advance_learn",
                        "trigger_phrases": ["超时未发货", "物流凭证", "退款"],
                        "proposal_only": True,
                        "auto_publish": False,
                    }
                ],
            },
            actor="workbench:tester",
        )
        self.assertEqual("pending_review", proposal["status"])
        self.service.review_proposal(proposal["id"], approve=True, actor="owner")
        published = self.service.publish_proposal(proposal["id"], actor="owner")
        skill = published.get("published_resource") or {}
        self.assertEqual("published", published["status"])
        self.assertTrue(skill.get("enabled"))
        self.assertIsNotNone(skill.get("id"))
        self.assertEqual(str(skill.get("id")), str(published.get("target_resource_id") or ""))
        summary = published.get("published_resource_summary") or {}
        self.assertEqual(summary.get("type"), "skill")
        self.assertEqual(summary.get("id"), skill.get("id"))
        phrases = skill.get("trigger_phrases") or []
        self.assertIn("超时未发货", phrases)
        self.assertIn("物流凭证", phrases)
        # Author-provided triggers in proposed JSON must win over evidence
        proposal2 = self.service.create_proposal(
            {
                "proposal_type": "skill",
                "title": "自定义触发 Skill",
                "proposed_content": json.dumps(
                    {
                        "name": "自定义触发 Skill",
                        "content": "正文",
                        "enabled": True,
                        "trigger_phrases": ["作者触发词"],
                    },
                    ensure_ascii=False,
                ),
                "evidence": [{"trigger_phrases": ["证据触发词"]}],
            },
            actor="tester",
        )
        self.service.review_proposal(proposal2["id"], approve=True, actor="owner")
        published2 = self.service.publish_proposal(proposal2["id"], actor="owner")
        phrases2 = (published2.get("published_resource") or {}).get("trigger_phrases") or []
        self.assertEqual(["作者触发词"], phrases2)



if __name__ == "__main__":
    unittest.main()
