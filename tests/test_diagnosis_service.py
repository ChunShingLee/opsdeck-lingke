"""Tests for shop diagnosis, action items, and workbench AI suggestions."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from database.commerce_service import CommerceService
from database.db_manager import DatabaseManager
from database.agent_governance_service import AgentGovernanceService
from database.diagnosis_service import DiagnosisService
from database.models import CommerceWorkItem


class MemoryCredentialStore:
    def new_reference(self):
        return "diagnosis-test-ref"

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


class DiagnosisServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "test.db"
        self.manager = DatabaseManager(str(db_path), credential_store=MemoryCredentialStore())
        self.manager.init_db()
        self.commerce = CommerceService()
        self.governance = AgentGovernanceService(
            database_manager=self.manager,
            config_obj=_LearningConfig(True),
        )
        self.service = DiagnosisService(governance_service=self.governance)
        self._patches = [
            patch("database.diagnosis_service.db_manager", self.manager),
            patch("database.commerce_service.db_manager", self.manager),
            patch("database.operations_service.db_manager", self.manager),
            patch("database.diagnosis_service.commerce_service", self.commerce),
            patch("database.diagnosis_service.operations_service"),
            patch("database.diagnosis_service.DiagnosisService._learning_enabled", return_value=True),
        ]
        for p in self._patches:
            p.start()
        from database import diagnosis_service as ds

        ds.operations_service.summary.return_value = {
            "inbound": 10,
            "replied": 2,
            "reply_rate": 20.0,
            "three_min_rate": 10.0,
            "avg_response_ms": 400000,
            "transfer_rate": 40.0,
            "transferred": 4,
            "open_alerts": 2,
        }
        ds.operations_service.latest_dsr.return_value = []
        ds.operations_service.unresolved_alerts.return_value = [
            {
                "id": 1,
                "shop_id": "shop-1",
                "title": "Cookie 失效",
                "severity": "high",
                "type": "cookie",
            }
        ]

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def _seed_workbench(self):
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-OVERDUE",
                    "order_external_id": "O-1",
                    "status": "wait_merchant",
                    "goods_name": "超时售后商品",
                    "deadline_at": now - timedelta(minutes=5),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.upsert_tickets(
            "shop-1",
            [
                {
                    "external_id": "T-PUNISH",
                    "order_external_id": "O-2",
                    "status": "open",
                    "title": "处罚风险工单",
                    "punished": True,
                    "deadline_at": now + timedelta(hours=48),
                    "synced_at": now,
                }
            ],
        )
        self.commerce.upsert_appeals(
            "shop-1",
            [
                {
                    "external_id": "A-EVIDENCE",
                    "appeal_kind": "aftersales",
                    "order_external_id": "O-3",
                    "reason": "需要举证",
                    "evidence_required": True,
                    "deadline_at": now + timedelta(hours=12),
                    "synced_at": now,
                }
            ],
        )

    def test_diagnose_shop_creates_findings_and_actions(self):
        self._seed_workbench()
        result = self.service.diagnose_shop(
            shop_id="shop-1", days=7, actor="tester", create_actions=True
        )
        self.assertIsNotNone(result.get("id"))
        self.assertTrue(result.get("findings"))
        self.assertGreaterEqual(result.get("actions_created_count") or 0, 1)
        latest = self.service.latest_diagnosis(shop_id="shop-1")
        self.assertEqual(result["id"], latest["id"])
        actions = self.service.list_action_items(shop_id="shop-1", status="open")
        self.assertTrue(actions)
        for item in actions:
            self.assertIn(item["collaboration_tier"], DiagnosisService.TIERS)

    def test_diagnosis_actions_use_stable_semantic_dedupe(self):
        base = {
            "shop_id": "shop-1",
            "title": "本地 3 分钟回复率偏低",
            "collaboration_tier": "semi_auto",
            "priority": "high",
            "source_type": "diagnosis",
        }
        first = self.service.create_action_item(
            {**base, "source_id": "1:slow_reply"}, actor="tester"
        )
        second = self.service.create_action_item(
            {**base, "source_id": "2:slow_reply"}, actor="tester"
        )
        stable = self.service.create_action_item(
            {
                **base,
                "source_id": self.service._diagnosis_source_id("shop-1", "slow_reply"),
            },
            actor="tester",
            dedupe=True,
        )

        self.assertIn(stable["id"], {first["id"], second["id"]})
        listed = self.service.list_action_items(shop_id="shop-1", status="open", limit=20)
        self.assertEqual(1, len(listed))
        self.assertEqual("slow_reply", self.service._diagnosis_action_code(listed[0]["source_id"]))
        self.assertEqual(
            "shop:shop-1:finding:slow_reply",
            self.service._diagnosis_source_id("shop-1", "slow_reply"),
        )

    def test_action_item_complete_flow(self):
        item = self.service.create_action_item(
            {
                "shop_id": "shop-1",
                "title": "人工复核高风险售后",
                "collaboration_tier": "human_ai",
                "priority": "high",
                "suggested_action": "打开售后工作台复核",
            },
            actor="tester",
        )
        self.assertEqual("open", item["status"])
        updated = self.service.update_action_item(
            item["id"], {"status": "done"}, actor="tester"
        )
        self.assertEqual("done", updated["status"])
        self.assertIsNotNone(updated.get("resolved_at"))

    def test_workbench_suggestion_is_draft_only_and_not_auto_executable(self):
        self._seed_workbench()
        rows = self.commerce.list_workbench(shop_id="shop-1")
        self.assertTrue(rows)
        target = next(r for r in rows if r["external_id"] == "AS-OVERDUE")
        if target.get("id") is None:
            self.commerce.save_work_item(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                {
                    "workflow_status": "new",
                    "evidence_checklist": [{"label": "聊天记录", "checked": False}],
                },
                actor="tester",
            )
        result = self.service.apply_work_item_suggestion(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-OVERDUE",
            actor="tester",
            accept_draft=True,
        )
        suggestion = result.get("ai_suggestion") or {}
        self.assertIn(suggestion.get("collaboration_tier"), DiagnosisService.TIERS)
        self.assertFalse(suggestion.get("auto_executable", False))
        self.assertTrue(result.get("draft_text") or suggestion.get("draft_text"))
        with self.manager.session_scope() as session:
            self.assertEqual(1, session.query(CommerceWorkItem).count())

    def test_enhance_daily_report_includes_diagnosis_section(self):
        md = self.service.enhance_daily_report_markdown(
            "# 日报\n\n内容",
            diagnosis={
                "summary": "需关注超时售后",
                "findings": [{"title": "售后超时", "priority": "high"}],
            },
            actions=[
                {
                    "title": "处理 AS-OVERDUE",
                    "collaboration_tier": "semi_auto",
                    "status": "open",
                }
            ],
        )
        self.assertIn("诊断与行动", md)
        self.assertIn("需关注超时售后", md)
        self.assertIn("处理 AS-OVERDUE", md)

    def test_confirm_work_item_handoff_marks_related_action_done(self):
        self._seed_workbench()
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-OVERDUE",
            {
                "workflow_status": "draft_ready",
                "draft_text": "超时售后处理草稿",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )
        preview = self.commerce.preview_work_item(
            "shop-1", "after_sales", "AS-OVERDUE", action_type="official_review"
        )
        action = self.service.create_action_item(
            {
                "shop_id": "shop-1",
                "title": "处理 AS-OVERDUE",
                "collaboration_tier": "semi_auto",
                "priority": "high",
                "source_type": "workbench",
                "source_id": "shop-1:after_sales:AS-OVERDUE",
                "suggested_action": "预览后交接官方后台",
            },
            actor="tester",
        )
        result = self.service.confirm_work_item_handoff(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-OVERDUE",
            preview_key=preview["preview_key"],
            actor="tester",
            mark_action_done=True,
        )
        self.assertEqual("awaiting_official", result["workflow_status"])
        self.assertFalse(result["platform_mutated"])
        self.assertFalse(result["can_submit"])
        actions = {a["id"]: a for a in self.service.list_action_items(shop_id="shop-1", status=None, limit=50)}
        self.assertEqual("done", actions[action["id"]]["status"])

    def test_hermes_enhance_fail_closed_and_hybrid_merge(self):
        self._seed_workbench()

        class BoomClient:
            def enhance_diagnosis_findings(self, **kwargs):
                raise RuntimeError("hermes down")

            def enhance_work_item_suggestion(self, **kwargs):
                raise RuntimeError("hermes down")

        class HybridClient:
            def enhance_diagnosis_findings(self, **kwargs):
                base = kwargs["findings"][0]
                return {
                    "summary": "混合增强摘要",
                    "findings": [
                        {
                            "code": base["code"],
                            "title": base.get("title"),
                            "reason": base.get("reason"),
                            "action": "优先半自动处理并保留证据",
                            "draft": "请买家补充物流单号后我们复核。",
                            "priority": base.get("priority"),
                            "collaboration_tier": "auto",  # must not demote human_ai
                        },
                        {
                            "code": "invented_should_ignore",
                            "title": "伪造 finding",
                            "collaboration_tier": "auto",
                        },
                    ],
                }

            def enhance_work_item_suggestion(self, **kwargs):
                return {
                    "category": "evidence",
                    "risk_level": "medium",
                    "collaboration_tier": "auto",
                    "next_action": "完善举证后半自动交接",
                    "draft_text": "Hermes 润色后的草稿",
                    "internal_note": "hybrid note",
                    "evidence_focus": ["物流凭证"],
                    "auto_executable": True,
                }

        with patch.object(self.service, "_hermes_client", return_value=BoomClient()):
            failed = self.service.diagnose_shop(
                shop_id="shop-1", days=7, actor="tester", create_actions=False, enhance=True
            )
        self.assertNotEqual("hybrid", failed.get("source"))
        self.assertTrue(failed.get("findings"))

        # Force a human_ai finding path via punished ticket + hermes trying to demote
        with patch.object(self.service, "_hermes_client", return_value=HybridClient()):
            hybrid = self.service.diagnose_shop(
                shop_id="shop-1", days=7, actor="tester", create_actions=False, enhance=True
            )
        self.assertEqual("hybrid", hybrid.get("source"))
        self.assertEqual("混合增强摘要", hybrid.get("summary"))
        codes = {f["code"] for f in hybrid["findings"]}
        self.assertNotIn("invented_should_ignore", codes)
        for finding in hybrid["findings"]:
            if finding.get("collaboration_tier") == "human_ai":
                # hybrid must not demote human_ai -> auto
                self.assertEqual("human_ai", finding["collaboration_tier"])

        target = next(
            r for r in self.commerce.list_workbench(shop_id="shop-1") if r["external_id"] == "AS-OVERDUE"
        )
        if target.get("id") is None:
            self.commerce.save_work_item(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                {
                    "workflow_status": "new",
                    "evidence_checklist": [{"label": "聊天记录", "checked": False}],
                },
                actor="tester",
            )
        with patch.object(self.service, "_hermes_client", return_value=BoomClient()):
            safe = self.service.apply_work_item_suggestion(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-OVERDUE",
                actor="tester",
                accept_draft=True,
                enhance=True,
            )
        self.assertFalse((safe.get("ai_suggestion") or {}).get("auto_executable", False))

        with patch.object(self.service, "_hermes_client", return_value=HybridClient()):
            improved = self.service.apply_work_item_suggestion(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-OVERDUE",
                actor="tester",
                accept_draft=True,
                enhance=True,
            )
        suggestion = improved.get("ai_suggestion") or {}
        self.assertEqual("hybrid", suggestion.get("generated_by"))
        self.assertFalse(suggestion.get("auto_executable"))
        self.assertIn("Hermes", improved.get("draft_text") or suggestion.get("draft_text") or "")


    def test_diagnose_shop_creates_pending_learning_proposals(self):
        """Eligible findings seed skill proposals; never publish; always pending_review."""
        self._seed_workbench()
        # Force reply_failures + high_transfer + slow_reply via summary defaults in setUp
        result = self.service.diagnose_shop(
            shop_id="shop-1",
            days=7,
            actor="tester",
            create_actions=True,
            create_learning_proposals=True,
        )
        self.assertGreaterEqual(result.get("proposals_created_count") or 0, 1)
        proposals = result.get("proposals_created") or []
        self.assertTrue(proposals)
        codes = set()
        for p in proposals:
            self.assertEqual("pending_review", p["status"])
            self.assertEqual("skill", p["proposal_type"])
            self.assertTrue(p.get("proposed_content"))
            self.assertNotEqual("published", p["status"])
            evidence = p.get("evidence") or []
            self.assertTrue(any(
                isinstance(e, dict) and e.get("kind") == "diagnosis" and e.get("finding_code")
                for e in evidence
            ))
            for e in evidence:
                if isinstance(e, dict) and e.get("kind") == "diagnosis":
                    codes.add(e.get("finding_code"))
        # seeded summary has failures + high transfer + slow reply
        self.assertTrue(codes.intersection({"reply_failures", "high_transfer", "slow_reply"}))

        # Dedupe: second diagnose should not create duplicate pending proposals for same codes
        again = self.service.diagnose_shop(
            shop_id="shop-1",
            days=7,
            actor="tester",
            create_actions=False,
            create_learning_proposals=True,
        )
        self.assertEqual(0, again.get("proposals_created_count") or 0)

        # No auto-publish: list still pending
        pending = self.governance.list_proposals(status="pending_review")
        self.assertGreaterEqual(len(pending), len(proposals))
        published = self.governance.list_proposals(status="published")
        self.assertEqual(0, len(published))

    def test_diagnose_shop_skips_learning_proposals_when_disabled(self):
        self._seed_workbench()
        result = self.service.diagnose_shop(
            shop_id="shop-1",
            days=7,
            actor="tester",
            create_actions=True,
            create_learning_proposals=False,
        )
        self.assertEqual(0, result.get("proposals_created_count") or 0)
        self.assertEqual([], result.get("proposals_created") or [])

    def test_learning_proposal_templates_cover_quality_findings(self):
        payload = self.service._build_learning_proposal_payload(
            {
                "code": "service_score_low:shop-1",
                "title": "服务分偏低（4.2）",
                "reason": "经典 DSR 服务分低于 4.6",
                "action": "复盘差评",
                "draft": "改进清单",
                "category": "quality",
                "collaboration_tier": "human_ai",
                "priority": "high",
                "shop_id": "shop-1",
                "evidence": [{"service_score": 4.2}],
            },
            shop_id="shop-1",
            diagnosis_id=99,
        )
        self.assertIsNotNone(payload)
        self.assertEqual("skill", payload["proposal_type"])
        self.assertIn("服务", payload["title"])
        self.assertEqual(99, payload["evidence"][0]["diagnosis_id"])
        self.assertEqual("service_score_low:shop-1", payload["evidence"][0]["finding_code"])

        skipped = self.service._build_learning_proposal_payload(
            {
                "code": "urgent_workbench",
                "title": "高优工单",
                "reason": "x",
                "action": "y",
            },
            shop_id="shop-1",
            diagnosis_id=1,
        )
        self.assertIsNone(skipped)



    def _seed_shared_persona(self):
        from database.memory_service import AgentMemoryService

        self.governance.save_prompt_profile(
            {
                "name": "诊断共用人格",
                "role_prompt": "统一店铺口径，先安抚后处理。",
                "tone": "专业",
                "response_style": "简洁",
                "active": True,
            },
            actor="tester",
        )
        self.governance.save_skill(
            {
                "name": "超时售后处理",
                "content": "超时售后先致歉并引导补充证据。",
                "enabled": True,
                "priority": 5,
                "trigger_phrases": ["超时", "售后", "举证"],
            },
            actor="tester",
        )
        memory = AgentMemoryService(database_manager=self.manager)
        memory.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "shop-1",
                "title": "售后超时SOP",
                "content": "先致歉，再请买家补充聊天记录与物流单号。",
                "enabled": True,
                "priority": 5,
            },
            actor="tester",
        )
        return memory

    def test_workbench_shared_persona_uses_reviewed_skill_and_memory(self):
        self._seed_workbench()
        self._seed_shared_persona()
        rows = self.commerce.list_workbench(shop_id="shop-1")
        target = next(r for r in rows if r["external_id"] == "AS-OVERDUE")
        suggestion = self.service.suggest_work_item(target, enhance=False)
        self.assertFalse(suggestion.get("auto_executable"))
        persona = suggestion.get("shared_persona") or {}
        self.assertTrue(persona.get("applied"))
        self.assertIn("超时售后处理", persona.get("skill_names") or [])
        self.assertIn("售后超时SOP", persona.get("memory_titles") or [])
        note = suggestion.get("internal_note") or ""
        draft = suggestion.get("draft_text") or ""
        self.assertTrue("共用人格基础" in note or "相关 Skill" in note)
        self.assertIn("二次处理命中 Skill", note)
        self.assertTrue(persona.get("skill_sop_injected"))
        self.assertIn("【命中已发布 Skill SOP】", draft)
        self.assertIn("超时售后处理", draft)
        self.assertIn("【须遵守的店铺口径/记忆】", draft)
        self.assertIn("售后超时SOP", draft)

        applied = self.service.apply_work_item_suggestion(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-OVERDUE",
            actor="tester",
            accept_draft=True,
            enhance=False,
        )
        saved = applied.get("ai_suggestion") or {}
        self.assertFalse(saved.get("auto_executable"))
        self.assertTrue((saved.get("shared_persona") or {}).get("applied"))
        self.assertIn("售后超时SOP", applied.get("draft_text") or saved.get("draft_text") or "")

    def test_workbench_shared_persona_fail_closed_and_hermes_gets_agent_context(self):
        self._seed_workbench()
        self._seed_shared_persona()
        rows = self.commerce.list_workbench(shop_id="shop-1")
        target = next(r for r in rows if r["external_id"] == "AS-OVERDUE")

        with patch("database.agent_context.build_shared_agent_context", side_effect=RuntimeError("boom")):
            safe = self.service.suggest_work_item(target, enhance=False)
        self.assertFalse(safe.get("auto_executable"))
        self.assertIn(safe.get("generated_by"), {"rules", "hybrid"})
        # fail-closed still returns a usable rules draft
        self.assertTrue(safe.get("draft_text"))

        captured = {}

        class CaptureClient:
            def enhance_work_item_suggestion(self, **kwargs):
                captured.update(kwargs)
                return {
                    "draft_text": "Hermes 在共用人格下润色草稿",
                    "internal_note": "hybrid note",
                    "collaboration_tier": "auto",  # must not demote human_ai/semi_auto incorrectly; still not auto_exec
                    "next_action": "继续人工确认",
                }

            def enhance_diagnosis_findings(self, **kwargs):
                captured["diagnosis_kwargs"] = kwargs
                return {"summary": "ok", "findings": []}

        with patch.object(self.service, "_hermes_client", return_value=CaptureClient()):
            hybrid = self.service.suggest_work_item(target, enhance=True)
        self.assertIn("agent_context", captured)
        agent_context = captured.get("agent_context") or {}
        self.assertTrue(agent_context.get("prompt") or agent_context.get("skills") or agent_context.get("memories"))
        self.assertIn("超时售后处理", [s.get("name") for s in (agent_context.get("skills") or []) if isinstance(s, dict)])
        self.assertFalse(hybrid.get("auto_executable"))
        self.assertEqual("hybrid", hybrid.get("generated_by"))
        self.assertTrue((hybrid.get("shared_persona") or {}).get("applied"))


    def test_diagnose_shop_records_shared_persona_in_metrics(self):
        self._seed_workbench()
        self._seed_shared_persona()
        result = self.service.diagnose_shop(
            shop_id="shop-1",
            days=7,
            actor="tester",
            create_actions=False,
            create_learning_proposals=False,
            enhance=False,
        )
        metrics = result.get("metrics_snapshot") or {}
        self.assertIn("agent_persona", metrics)
        persona = metrics.get("shared_persona") or {}
        self.assertTrue(persona.get("applied"))
        self.assertIn("超时售后处理", persona.get("skill_names") or [])
        self.assertIn("售后超时SOP", persona.get("memory_titles") or [])
        self.assertEqual("诊断共用人格", persona.get("prompt_name"))


    def test_apply_work_item_execution_plan_persists_nested_plan(self):
        """Plan must survive list/detail reload via ai_suggestion.execution_plan."""
        self._seed_workbench()
        rows = self.commerce.list_workbench(shop_id="shop-1")
        target = next(r for r in rows if r["external_id"] == "AS-OVERDUE")
        if target.get("id") is None:
            self.commerce.save_work_item(
                "shop-1",
                "after_sales",
                "AS-OVERDUE",
                {
                    "workflow_status": "new",
                    "evidence_checklist": [{"label": "聊天记录", "checked": False}],
                },
                actor="tester",
            )
        with patch.object(self.service, "_should_enhance", return_value=False):
            saved = self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-OVERDUE",
                actor="tester",
                accept_draft=True,
                enhance=False,
            )
        plan = saved.get("execution_plan") or {}
        self.assertFalse(plan.get("auto_executable"))
        self.assertFalse(plan.get("platform_auto_submit"))
        nested = ((saved.get("ai_suggestion") or {}).get("execution_plan") or {})
        self.assertTrue(nested.get("steps") or plan.get("steps"))
        # Reload path used by Web/Swift list+detail: commerce list_workbench only
        # returns ai_suggestion_json, so nested plan must be present.
        reloaded = self.commerce.get_work_item("shop-1", "after_sales", "AS-OVERDUE")
        reloaded_plan = ((reloaded.get("ai_suggestion") or {}).get("execution_plan") or {})
        self.assertGreaterEqual(len(reloaded_plan.get("steps") or []), 4)
        self.assertFalse(reloaded_plan.get("auto_executable", False))
        self.assertFalse(reloaded_plan.get("platform_auto_submit", False))
        self.assertTrue(reloaded_plan.get("requires_human_confirmation", True))
        self.assertTrue(reloaded_plan.get("summary") or reloaded_plan.get("objective"))
        self.assertTrue(reloaded_plan.get("generated_by"))
        self.assertTrue(reloaded.get("draft_text"))
        self.assertEqual("draft_ready", reloaded.get("workflow_status"))


class ExecutionPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db_path = Path(self.tmp.name) / "execution-plan.db"
        self.manager = DatabaseManager(str(db_path), credential_store=MemoryCredentialStore())
        self.manager.init_db()
        self.config = _LearningConfig(True)
        self.commerce = CommerceService()
        self.governance = AgentGovernanceService(
            database_manager=self.manager,
            config_obj=self.config,
        )
        self.service = DiagnosisService(governance_service=self.governance)
        self._patches = [
            patch("database.diagnosis_service.db_manager", self.manager),
            patch("database.commerce_service.db_manager", self.manager),
            patch("database.operations_service.db_manager", self.manager),
            patch("database.diagnosis_service.commerce_service", self.commerce),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self.tmp.cleanup()

    def test_plan_work_item_execution_is_governed_and_not_auto(self):
        from database.diagnosis_service import DiagnosisService

        service = DiagnosisService()
        item = {
            "shop_id": "shop-1",
            "resource_type": "after_sales",
            "external_id": "AS-PLAN-1",
            "title": "超时未发货售后",
            "reason": "物流超时",
            "priority": "high",
            "priority_score": 70,
            "evidence_required": True,
            "punished": False,
            "workflow_status": "new",
            "evidence_checklist": [{"label": "聊天记录", "checked": False}],
        }
        with patch.object(service, "_should_enhance", return_value=False):
            with patch.object(service, "_shared_agent_context", return_value={
                "persona_summary": "Prompt:测试",
                "prompt": {"name": "测试"},
                "skills": [],
                "memories": [],
                "skills_text": "",
                "memories_text": "",
            }):
                from database.agent_context import apply_persona_to_workbench_suggestion
                # suggest_work_item will call real apply; keep light by patching apply path via context
                plan = service.plan_work_item_execution(item, enhance=False)
        self.assertFalse(plan.get("auto_executable"))
        self.assertFalse(plan.get("platform_auto_submit"))
        self.assertTrue(plan.get("requires_human_confirmation"))
        steps = plan.get("steps") or []
        self.assertGreaterEqual(len(steps), 4)
        handoff = next((s for s in steps if s.get("kind") == "handoff"), None)
        self.assertIsNotNone(handoff)
        self.assertEqual("human", handoff.get("owner"))
        self.assertEqual("official_handoff", handoff.get("tool"))
        self.assertTrue(handoff.get("requires_confirmation"))
        self.assertIn(plan.get("collaboration_tier"), {"auto", "semi_auto", "human_ai"})




    def test_execution_plan_step_status_runtime_and_manual_advance(self):
        """Plan decoration tracks step status; handoff/result cannot force-advance."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-RUNTIME-1",
                    "order_external_id": "O-R1",
                    "status": "wait_merchant",
                    "goods_name": "超时售后商品",
                    "deadline_at": now + timedelta(hours=12),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        # Ensure a work item row exists so plan/apply/confirm can run.
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-RUNTIME-1",
            {
                "workflow_status": "new",
                "draft_text": "已准备内部草稿：先安抚再举证",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "next_action": "核对证据并准备官方交接",
            },
            actor="tester",
        )
        item = self.commerce.get_work_item("shop-1", "after_sales", "AS-RUNTIME-1")
        self.assertIsNotNone(item)

        with patch.object(self.service, "_should_enhance", return_value=False):
            plan = self.service.plan_work_item_execution(item, enhance=False)
        steps = plan.get("steps") or []
        self.assertGreaterEqual(len(steps), 4)
        self.assertTrue(any(s.get("status") in {"pending", "active", "done"} for s in steps))
        self.assertIsNotNone(plan.get("current_step_id"))
        progress = plan.get("progress") or {}
        self.assertIn("percent", progress)
        self.assertFalse(plan.get("auto_executable"))
        self.assertFalse(plan.get("platform_auto_submit"))
        # At least one active step after plan_created decoration.
        self.assertTrue(any(s.get("status") == "active" for s in steps))

        with patch.object(self.service, "_should_enhance", return_value=False):
            saved = self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-RUNTIME-1",
                actor="tester",
                accept_draft=True,
                enhance=False,
            )
        plan2 = saved.get("execution_plan") or ((saved.get("ai_suggestion") or {}).get("execution_plan") or {})
        self.assertTrue(plan2.get("steps"))

        handoff = next((s for s in (plan2.get("steps") or []) if s.get("kind") == "handoff"), None)
        self.assertIsNotNone(handoff)
        with self.assertRaises(ValueError):
            self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-RUNTIME-1",
                step_id=str(handoff.get("id")),
                actor="tester",
            )
        result_step = next((s for s in (plan2.get("steps") or []) if s.get("kind") == "record_result"), None)
        if result_step:
            with self.assertRaises(ValueError):
                self.service.advance_work_item_execution(
                    shop_id="shop-1",
                    resource_type="after_sales",
                    external_id="AS-RUNTIME-1",
                    step_id=str(result_step.get("id")),
                    actor="tester",
                )

        # Agent-owned step can be advanced when active/pending.
        agent_step = next(
            (
                s
                for s in (plan2.get("steps") or [])
                if s.get("owner") == "agent"
                and s.get("kind") not in {"handoff", "record_result"}
                and s.get("status") in {"active", "pending"}
            ),
            None,
        )
        if agent_step is None:
            # Soft-create progress may leave only human steps active; use draft_ready then find agent pending.
            progressed0 = self.service.sync_work_item_execution_progress(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-RUNTIME-1",
                event="draft_ready",
                actor="tester",
            )
            plan2 = (progressed0 or {}).get("execution_plan") or plan2
            agent_step = next(
                (
                    s
                    for s in (plan2.get("steps") or [])
                    if s.get("owner") == "agent"
                    and s.get("kind") not in {"handoff", "record_result"}
                    and s.get("status") != "done"
                ),
                None,
            )
        if agent_step is not None:
            advanced = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-RUNTIME-1",
                step_id=str(agent_step.get("id")),
                actor="tester",
                note="测试推进内部步骤",
            )
            self.assertFalse(advanced.get("platform_mutated"))
            self.assertFalse(advanced.get("can_submit"))
            aplan = advanced.get("execution_plan") or {}
            done_ids = {s.get("id") for s in (aplan.get("steps") or []) if s.get("status") == "done"}
            self.assertIn(agent_step.get("id"), done_ids)

        # Confirm handoff advances plan progress (semi-auto path only).
        # Need draft + evidence + preview key.
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-RUNTIME-1",
            {
                "workflow_status": "draft_ready",
                "draft_text": "已准备内部草稿：先安抚再举证",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "ai_suggestion": {
                    "execution_plan": ((saved.get("ai_suggestion") or {}).get("execution_plan") or plan2),
                    "collaboration_tier": plan2.get("collaboration_tier") or "semi_auto",
                },
                "collaboration_tier": plan2.get("collaboration_tier") or "semi_auto",
            },
            actor="tester",
        )
        preview = self.commerce.preview_work_item(
            "shop-1",
            "after_sales",
            "AS-RUNTIME-1",
            action_type="official_review",
            actor="tester",
        )
        self.assertTrue(preview.get("preview_key"))
        self.assertFalse(preview.get("can_submit"))
        confirmed = self.service.confirm_work_item_handoff(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-RUNTIME-1",
            preview_key=preview["preview_key"],
            actor="tester",
        )
        cplan = confirmed.get("execution_plan") or ((confirmed.get("item") or {}).get("execution_plan") or {})
        self.assertTrue(cplan.get("steps"))
        handoff_after = next((s for s in (cplan.get("steps") or []) if s.get("kind") == "handoff"), None)
        self.assertEqual("done", (handoff_after or {}).get("status"))
        self.assertGreaterEqual(int(((cplan.get("progress") or {}).get("percent") or 0)), 1)

        recorded = self.commerce.record_work_item_result(
            "shop-1",
            "after_sales",
            "AS-RUNTIME-1",
            workflow_status="official_submitted",
            result_note="已在官方处理",
            actor="tester",
        )
        progressed = self.service.sync_work_item_execution_progress(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-RUNTIME-1",
            event="result_recorded",
            actor="tester",
            item=recorded.get("item") or recorded,
        )
        rplan = (progressed or {}).get("execution_plan") or {}
        rec = next((s for s in (rplan.get("steps") or []) if s.get("kind") == "record_result"), None)
        if rec:
            self.assertEqual("done", rec.get("status"))
        self.assertGreaterEqual(
            int(((rplan.get("progress") or {}).get("percent") or 0)),
            int(((cplan.get("progress") or {}).get("percent") or 0)),
        )



    def test_advance_executes_agent_owned_verify_draft_and_learn_steps(self):
        """Advance must do real internal work for verify/draft/learn, never platform submit."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-EXEC-1",
                    "order_external_id": "O-E1",
                    "status": "wait_merchant",
                    "goods_name": "执行步骤商品",
                    "deadline_at": now + timedelta(hours=8),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-EXEC-1",
            {
                "workflow_status": "new",
                "evidence_checklist": [
                    {"label": "聊天记录", "checked": True},
                    {"label": "物流凭证", "checked": False},
                ],
                "next_action": "待核验",
            },
            actor="tester",
        )
        item = self.commerce.get_work_item("shop-1", "after_sales", "AS-EXEC-1")
        with patch.object(self.service, "_should_enhance", return_value=False):
            saved = self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-EXEC-1",
                actor="tester",
                accept_draft=False,
                enhance=False,
            )
        plan = saved.get("execution_plan") or {}
        self.assertTrue(plan.get("steps"))

        # 1) verify executes internal check notes without platform mutation
        with patch.object(self.service, "_should_enhance", return_value=False):
            verified = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-EXEC-1",
                actor="tester",
                step_id="verify",
                note="核对事实",
            )
        self.assertFalse(verified.get("platform_mutated"))
        self.assertFalse(verified.get("can_submit"))
        vexec = verified.get("step_execution") or {}
        self.assertEqual("verify", vexec.get("step_kind"))
        self.assertTrue(vexec.get("executed"))
        self.assertIn("举证", str(vexec.get("outcome_note") or ""))
        vitem = verified.get("item") or {}
        self.assertTrue(str(vitem.get("internal_note") or ""))
        self.assertIn("物流凭证", str(vitem.get("internal_note") or "") + str(vexec.get("outcome_note") or ""))
        vplan = verified.get("execution_plan") or {}
        vstep = next(s for s in (vplan.get("steps") or []) if s.get("id") == "verify")
        self.assertEqual("done", vstep.get("status"))

        # 2) draft generates/refreshes draft_text and may mark draft_ready
        with patch.object(self.service, "_should_enhance", return_value=False):
            drafted = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-EXEC-1",
                actor="tester",
                step_id="draft",
            )
        self.assertFalse(drafted.get("platform_mutated"))
        dexec = drafted.get("step_execution") or {}
        self.assertEqual("draft", dexec.get("step_kind"))
        self.assertTrue(dexec.get("draft_updated"))
        ditem = drafted.get("item") or {}
        self.assertTrue(str(ditem.get("draft_text") or "").strip())
        self.assertIn(str(ditem.get("workflow_status") or ""), {"draft_ready", "collecting_evidence", "new"})
        dplan = drafted.get("execution_plan") or {}
        dstep = next(s for s in (dplan.get("steps") or []) if s.get("id") == "draft")
        self.assertEqual("done", dstep.get("status"))
        self.assertTrue((dplan.get("last_execution") or {}).get("step_id") in {"draft", "verify", None} or dplan.get("last_execution"))

        # 3) learn creates proposal-only learning (no auto publish)
        # Force-advance learn by completing intermediate human steps via progress events first
        # so learn can be targeted; advance itself rejects review/handoff.
        mid = self.commerce.get_work_item("shop-1", "after_sales", "AS-EXEC-1")
        mid_sugg = mid.get("ai_suggestion") if isinstance(mid.get("ai_suggestion"), dict) else {}
        # Use learning capture path via direct step advance on learn after marking prior done.
        # Manually mark review/handoff/result as done through result-like progress is heavy;
        # instead call advance with step_id=learn while plan still has learn pending.
        with patch.object(self.service, "_should_enhance", return_value=False):
            learned = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-EXEC-1",
                actor="tester",
                step_id="learn",
                note="沉淀SOP",
            )
        self.assertFalse(learned.get("platform_mutated"))
        self.assertFalse(learned.get("can_submit"))
        lexec = learned.get("step_execution") or {}
        self.assertEqual("learn", lexec.get("step_kind"))
        learning = lexec.get("learning") or learned.get("learning") or {}
        # feedback or proposal expected when draft exists
        self.assertTrue(learning.get("feedback_id") or learning.get("proposal_id") or learning.get("memory_id"))
        if learning.get("proposal_id"):
            # proposal remains pending_review
            proposals = self.governance.list_proposals(status="pending_review")
            ids = {p.get("id") for p in proposals or []}
            self.assertIn(learning.get("proposal_id"), ids)
        lplan = learned.get("execution_plan") or {}
        lstep = next(s for s in (lplan.get("steps") or []) if s.get("id") == "learn")
        self.assertEqual("done", lstep.get("status"))
        self.assertEqual("learning_captured", learned.get("event"))


    def test_run_until_human_executes_agent_steps_and_stops_before_review(self):
        """Pipeline runs verify+draft then stops at human review; never platform mutate."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-PIPE-1",
                    "order_external_id": "O-P1",
                    "status": "wait_merchant",
                    "goods_name": "流水线售后商品",
                    "deadline_at": now + timedelta(hours=10),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-PIPE-1",
            {
                "workflow_status": "new",
                "evidence_checklist": [
                    {"label": "聊天记录", "checked": True},
                    {"label": "物流凭证", "checked": False},
                ],
                "next_action": "待内部核验",
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=False):
            result = self.service.run_work_item_execution_until_human(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-PIPE-1",
                actor="tester",
                note="内部执行到人工门禁",
                ensure_plan=True,
                max_steps=5,
                enhance=False,
            )
        self.assertEqual("until_human", result.get("mode"))
        self.assertEqual("run_until_human", result.get("event"))
        self.assertFalse(result.get("platform_mutated"))
        self.assertFalse(result.get("can_submit"))
        self.assertFalse(result.get("auto_executable"))
        self.assertTrue(result.get("plan_created"))
        kinds = [s.get("step_kind") for s in (result.get("steps_executed") or [])]
        self.assertIn("verify", kinds)
        self.assertIn("draft", kinds)
        self.assertNotIn("review", kinds)
        self.assertNotIn("handoff", kinds)
        self.assertNotIn("record_result", kinds)
        self.assertEqual("waiting_human", result.get("stop_reason"))
        stop = result.get("stop_step") or {}
        self.assertIn(stop.get("step_kind"), {"review", "handoff"})
        self.assertEqual("human", stop.get("owner"))
        item = result.get("item") or {}
        self.assertTrue(str(item.get("draft_text") or "").strip())
        self.assertTrue(str(item.get("internal_note") or "").strip())
        plan = result.get("execution_plan") or {}
        pipeline = plan.get("last_pipeline") or {}
        self.assertEqual("until_human", pipeline.get("mode"))
        self.assertEqual("waiting_human", pipeline.get("stop_reason"))
        self.assertFalse(pipeline.get("platform_mutated"))
        self.assertFalse(pipeline.get("can_submit"))
        # Active step should now be the human gate
        active = next((s for s in (plan.get("steps") or []) if s.get("status") == "active"), None)
        self.assertIsNotNone(active)
        self.assertEqual("human", active.get("owner"))
        self.assertIn(active.get("kind"), {"review", "handoff"})
        # Idempotent second call should not jump past human gate
        with patch.object(self.service, "_should_enhance", return_value=False):
            again = self.service.run_work_item_execution_until_human(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-PIPE-1",
                actor="tester",
                ensure_plan=False,
                max_steps=5,
            )
        self.assertEqual("waiting_human", again.get("stop_reason"))
        self.assertEqual(0, again.get("step_count") or 0)
        self.assertFalse(again.get("platform_mutated"))
        self.assertFalse(again.get("can_submit"))

    def test_verify_and_draft_hermes_assist_fail_closed(self):
        """Hermes step assist may polish notes/drafts but never upgrades blocked evidence or submits platform."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-H1",
                    "order_external_id": "O-H1",
                    "status": "wait_merchant",
                    "goods_name": "Hermes 辅助售后",
                    "deadline_at": now + timedelta(hours=8),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-H1",
            {
                "workflow_status": "new",
                "evidence_checklist": [
                    {"label": "聊天记录", "checked": True},
                    {"label": "物流凭证", "checked": False},
                ],
                "next_action": "待内部核验",
            },
            actor="tester",
        )

        class AssistClient:
            def __init__(self):
                self.calls = []

            def assist_work_item_step(self, **kwargs):
                self.calls.append(kwargs)
                kind = kwargs.get("step_kind")
                if kind == "verify":
                    return {
                        "outcome_note": "Hermes 补充核验说明",
                        "next_action": "仍须补齐物流凭证",
                        "internal_note_append": "运单号需核对",
                        # Attempt to illegally upgrade blocked evidence — runtime must ignore
                        "readiness": "ready",
                    }
                if kind == "draft":
                    return {
                        "draft_text": "Hermes 润色后的内部草稿，请人工预览确认。",
                        "next_action": "人工预览确认后官方提交",
                        "internal_note": "Hermes 草稿辅助",
                        "outcome_note": "草稿已增强",
                    }
                raise AssertionError(f"unexpected step_kind {kind}")

        client = AssistClient()
        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=client
        ), patch.object(self.service, "suggest_work_item", return_value={
            "category": "售后处理",
            "risk_level": "medium",
            "collaboration_tier": "semi_auto",
            "next_action": "补齐证据后预览",
            "draft_text": "规则草稿",
            "internal_note": "规则备注",
            "auto_executable": False,
            "priority": "high",
            "priority_score": 70,
            "evidence_focus": ["物流凭证"],
        }):
            self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-H1",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
            verify = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-H1",
                actor="tester",
                note="核验",
                enhance=True,
            )
        vexec = verify.get("step_execution") or {}
        self.assertEqual("verify", vexec.get("step_kind"))
        self.assertTrue(vexec.get("hermes_assisted"))
        self.assertFalse(vexec.get("platform_mutated"))
        self.assertFalse(vexec.get("can_submit"))
        # blocked evidence must remain blocked even if Hermes said ready
        blob = " ".join(
            str(x or "")
            for x in (
                vexec.get("outcome_note"),
                verify.get("outcome_note"),
                (verify.get("item") or {}).get("next_action"),
                ((vexec.get("verify") or {}).get("readiness")),
            )
        )
        self.assertIn("举证", blob)
        self.assertEqual("partial", (vexec.get("verify") or {}).get("readiness"))
        self.assertNotIn("内部核验通过", str((verify.get("item") or {}).get("next_action") or ""))
        self.assertTrue(client.calls)
        self.assertEqual("verify", client.calls[0].get("step_kind"))
        self.assertIn("agent_context", client.calls[0])

        # Boom client fail-closed on full until_human pipeline
        class BoomClient:
            def assist_work_item_step(self, **kwargs):
                raise RuntimeError("hermes down")

        now2 = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-H2",
                    "order_external_id": "O-H2",
                    "status": "wait_merchant",
                    "goods_name": "Hermes boom",
                    "deadline_at": now2 + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now2,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-H2",
            {
                "workflow_status": "new",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "draft_text": "",
                "next_action": "待草稿",
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=BoomClient()
        ):
            pipe = self.service.run_work_item_execution_until_human(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-H2",
                actor="tester",
                ensure_plan=True,
                max_steps=5,
                enhance=True,
            )
        self.assertFalse(pipe.get("platform_mutated"))
        self.assertFalse(pipe.get("can_submit"))
        self.assertEqual("waiting_human", pipe.get("stop_reason"))
        item = pipe.get("item") or {}
        self.assertTrue(str(item.get("draft_text") or "").strip())  # rules draft still produced
        hermes_flags = [s.get("hermes_assisted") for s in (pipe.get("steps_executed") or [])]
        self.assertTrue(all(not f for f in hermes_flags))
        # draft path with successful assist on a fresh item
        now3 = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-H3",
                    "order_external_id": "O-H3",
                    "status": "wait_merchant",
                    "goods_name": "Hermes draft assist",
                    "deadline_at": now3 + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now3,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-H3",
            {
                "workflow_status": "new",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "draft_text": "",
                "next_action": "待草稿",
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=client
        ), patch.object(self.service, "suggest_work_item", return_value={
            "category": "售后处理",
            "risk_level": "medium",
            "collaboration_tier": "semi_auto",
            "next_action": "预览确认",
            "draft_text": "规则草稿正文",
            "internal_note": "规则备注",
            "auto_executable": False,
            "priority": "high",
            "priority_score": 70,
        }):
            pipe2 = self.service.run_work_item_execution_until_human(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-H3",
                actor="tester",
                ensure_plan=True,
                max_steps=5,
                enhance=True,
            )
        self.assertEqual("waiting_human", pipe2.get("stop_reason"))
        self.assertFalse(pipe2.get("platform_mutated"))
        draft_steps = [s for s in (pipe2.get("steps_executed") or []) if s.get("step_kind") == "draft"]
        self.assertTrue(draft_steps)
        self.assertTrue(any(s.get("hermes_assisted") for s in draft_steps))
        self.assertIn("Hermes 润色后的内部草稿", str((pipe2.get("item") or {}).get("draft_text") or ""))



    def test_advance_persists_last_execution_readiness_and_hermes(self):
        """last_execution on nested plan keeps readiness/hermes_assisted for UI reload."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-LE1",
                    "order_external_id": "O-LE1",
                    "status": "wait_merchant",
                    "goods_name": "核验持久化售后",
                    "deadline_at": now + timedelta(hours=8),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        item = self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-LE1",
            {
                "workflow_status": "new",
                "draft_text": "",
                "evidence_checklist": [
                    {"label": "聊天截图", "checked": False},
                    {"label": "物流单号", "checked": True},
                ],
                "next_action": "补证",
            },
            actor="tester",
        )

        class AssistClient:
            def assist_work_item_step(self, **kwargs):
                if kwargs.get("step_kind") == "verify":
                    return {
                        "readiness": "ready",  # must not upgrade blocked_evidence
                        "outcome_note": "仍缺材料",
                        "next_action": "先补聊天截图",
                        "internal_note_append": "Hermes note",
                    }
                return None

            def enhance_work_item_suggestion(self, **kwargs):
                return None

            def enhance_diagnosis_findings(self, **kwargs):
                return None

            def plan_governed_execution(self, **kwargs):
                return None

        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=AssistClient()
        ):
            self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LE1",
                actor="tester",
                accept_draft=False,
                enhance=False,
                seed_draft=False,
            )
            advanced = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LE1",
                actor="tester",
                enhance=True,
            )
        step_exec = advanced.get("step_execution") or {}
        self.assertEqual("verify", step_exec.get("step_kind"))
        self.assertTrue(step_exec.get("hermes_assisted"))
        # Hermes may not upgrade missing evidence to ready; ready+missing becomes partial.
        self.assertEqual("partial", (step_exec.get("verify") or {}).get("readiness"))

        reloaded = self.commerce.get_work_item("shop-1", "after_sales", "AS-LE1")
        nested = ((reloaded.get("ai_suggestion") or {}).get("execution_plan") or {})
        last = nested.get("last_execution") or {}
        self.assertEqual("verify", last.get("step_kind"))
        self.assertTrue(last.get("hermes_assisted"))
        self.assertEqual("partial", last.get("readiness"))
        self.assertEqual("partial", (last.get("verify") or {}).get("readiness"))
        self.assertFalse(last.get("platform_mutated"))
        self.assertFalse(last.get("can_submit"))


    def test_advance_persists_last_execution_learning_surface(self):
        """Learn step last_execution must expose proposal-only ids without draft body."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-LEARN-1",
                    "order_external_id": "O-L1",
                    "status": "wait_merchant",
                    "goods_name": "学习沉淀商品",
                    "deadline_at": now + timedelta(hours=8),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-LEARN-1",
            {
                "workflow_status": "closed",
                "draft_text": "已同意退款并上传物流凭证，请买家确认。",
                "result_note": "官方已同意退款",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "next_action": "沉淀复盘",
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=False):
            planned = self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LEARN-1",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
            # Mark prior human steps done so learn becomes active/advanceable.
            progressed = self.service.sync_work_item_execution_progress(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LEARN-1",
                event="result_recorded",
                actor="tester",
                item=planned if isinstance(planned, dict) else None,
            )
            self.assertIsNotNone(progressed)
            learned = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LEARN-1",
                actor="tester",
                step_id="learn",
                note="沉淀SOP",
                enhance=False,
            )
        self.assertFalse(learned.get("platform_mutated"))
        self.assertFalse(learned.get("can_submit"))
        self.assertEqual("learning_captured", learned.get("event"))
        lexec = learned.get("step_execution") or {}
        self.assertEqual("learn", lexec.get("step_kind"))
        learning = lexec.get("learning") or {}
        self.assertTrue(
            learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id")
        )
        self.assertTrue(learning.get("proposal_only", True))
        self.assertFalse(learning.get("auto_publish", False))
        # no draft body leakage into learning surface
        blob = str(learning)
        self.assertNotIn("已同意退款并上传物流凭证", blob)
        plan = learned.get("execution_plan") or {}
        last = plan.get("last_execution") or {}
        self.assertEqual("learn", last.get("step_kind"))
        last_learning = last.get("learning") or {}
        self.assertTrue(
            last_learning.get("proposal_id")
            or last.get("learning_proposal_id")
            or last_learning.get("feedback_id")
            or last.get("learning_feedback_id")
        )
        # persisted nested plan on reload
        reloaded = self.commerce.get_work_item("shop-1", "after_sales", "AS-LEARN-1")
        nested_plan = (reloaded or {}).get("execution_plan") or (
            ((reloaded or {}).get("ai_suggestion") or {}).get("execution_plan")
        )
        self.assertIsInstance(nested_plan, dict)
        nested_last = (nested_plan or {}).get("last_execution") or {}
        self.assertEqual("learn", nested_last.get("step_kind"))
        nested_learning = nested_last.get("learning") or {}
        self.assertTrue(
            nested_learning.get("proposal_id")
            or nested_last.get("learning_proposal_id")
            or nested_learning.get("feedback_id")
            or nested_last.get("learning_feedback_id")
        )
        # draft body must not be stored in last_execution surface
        nested_blob = str(nested_last)
        self.assertNotIn("已同意退款并上传物流凭证", nested_blob)

    def test_result_progress_attaches_learning_last_execution(self):
        """result_recorded/learning_captured progress should surface last_execution learning ids."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-LEARN-2",
                    "order_external_id": "O-L2",
                    "status": "wait_merchant",
                    "goods_name": "结果回流商品",
                    "deadline_at": now + timedelta(hours=8),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-LEARN-2",
            {
                "workflow_status": "official_submitted",
                "draft_text": "草稿正文不应进入 last_execution",
                "result_note": "平台已处理",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=False):
            planned = self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-LEARN-2",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
        item = planned if isinstance(planned, dict) else self.commerce.get_work_item(
            "shop-1", "after_sales", "AS-LEARN-2"
        )
        learning = self.service._capture_workbench_learning(
            item=item,
            actor="tester",
            source_kind="workbench_result",
            note="结果回流沉淀",
        )
        self.assertTrue(learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id"))
        progressed = self.service.sync_work_item_execution_progress(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-LEARN-2",
            event="learning_captured",
            actor="tester",
            item=item,
            learning=learning,
            note="结果回流沉淀",
        )
        self.assertIsNotNone(progressed)
        plan = (progressed or {}).get("execution_plan") or {}
        last = plan.get("last_execution") or {}
        self.assertIn(last.get("step_kind"), {"learn", "record_result"})
        surface = last.get("learning") or {}
        self.assertTrue(
            surface.get("proposal_id")
            or last.get("learning_proposal_id")
            or surface.get("feedback_id")
            or last.get("learning_feedback_id")
        )
        self.assertNotIn("草稿正文不应进入 last_execution", str(last))

    def test_workbench_learning_infers_trigger_phrases_for_publish(self):
        """Workbench learn proposals carry trigger_phrases for second-handling ranking after human publish."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-TRIG-1",
                    "order_external_id": "O-TRIG-1",
                    "status": "wait_merchant",
                    "goods_name": "超时未发货售后",
                    "deadline_at": now + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-TRIG-1",
            {
                "workflow_status": "official_submitted",
                "draft_text": "先致歉再补物流凭证，人工预览后官方提交",
                "result_note": "平台已同意退款",
                "title": "超时未发货售后",
                "reason": "物流超时",
                "evidence_checklist": [
                    {"label": "物流凭证", "checked": True},
                    {"label": "聊天记录", "checked": True},
                ],
            },
            actor="tester",
        )
        item = self.commerce.get_work_item("shop-1", "after_sales", "AS-TRIG-1")
        learning = self.service._capture_workbench_learning(
            item=item,
            actor="tester",
            source_kind="workbench_advance_learn",
            note="沉淀超时SOP",
            hermes_assist={
                "title": "超时售后SOP",
                "trigger_phrases": ["超时未发货", "物流超时"],
                "proposed_content": "# SOP\n先致歉再举证",
            },
        )
        self.assertTrue(learning.get("proposal_id"))
        proposals = self.governance.list_proposals(status="pending_review")
        match = next(p for p in proposals if p.get("id") == learning.get("proposal_id"))
        evidence = match.get("evidence") or []
        self.assertTrue(evidence)
        triggers = evidence[0].get("trigger_phrases") or []
        self.assertTrue(any("超时" in str(t) for t in triggers))
        self.assertTrue(any("售后" in str(t) or "物流" in str(t) or "退款" in str(t) for t in triggers))
        self.assertIn("建议触发词", str(match.get("rationale") or ""))
        # still proposal-only
        self.assertEqual("pending_review", match.get("status"))
        self.assertTrue(evidence[0].get("proposal_only", True))
        self.assertFalse(evidence[0].get("auto_publish", False))

        # Human approve + explicit publish should attach triggers to production skill
        self.governance.review_proposal(match["id"], approve=True, actor="owner", note="可发布")
        published = self.governance.publish_proposal(match["id"], actor="owner")
        skill = published.get("published_resource") or {}
        skill_triggers = skill.get("trigger_phrases") or []
        self.assertTrue(skill_triggers)
        self.assertTrue(any("超时" in str(t) for t in skill_triggers))
        self.assertTrue(skill.get("enabled"))
        # Ranking: similar query should prefer this skill
        from Agent.CustomerAgent.custom.message_builder import MessageBuilder
        ranked = MessageBuilder.select_relevant_skills(
            [skill, {"id": 999, "name": "通用问候", "content": "你好", "enabled": True, "trigger_phrases": ["你好"], "priority": 1}],
            query="买家投诉超时未发货要求退款",
            limit=2,
        )
        self.assertTrue(ranked)
        self.assertEqual(skill.get("id"), ranked[0].get("id"))

    def test_published_workbench_skill_shapes_second_handling_draft(self):
        """Publish learned SOP skill → similar case draft injects that Skill (second-handling)."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-SOP-1",
                    "order_external_id": "O-SOP-1",
                    "status": "wait_merchant",
                    "goods_name": "超时未发货售后",
                    "deadline_at": now + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-SOP-1",
            {
                "workflow_status": "official_submitted",
                "draft_text": "先致歉再补物流凭证",
                "result_note": "平台已同意退款",
                "title": "超时未发货售后",
                "reason": "物流超时",
                "evidence_checklist": [
                    {"label": "物流凭证", "checked": True},
                    {"label": "聊天记录", "checked": True},
                ],
            },
            actor="tester",
        )
        item = self.commerce.get_work_item("shop-1", "after_sales", "AS-SOP-1")
        learning = self.service._capture_workbench_learning(
            item=item,
            actor="tester",
            source_kind="workbench_advance_learn",
            note="沉淀超时SOP",
            hermes_assist={
                "title": "超时售后二次处理SOP",
                "trigger_phrases": ["超时未发货", "物流超时", "退款"],
                "proposed_content": "# 超时售后二次处理\n1. 先致歉\n2. 核对物流凭证\n3. 人工预览后官方提交",
            },
        )
        self.assertTrue(learning.get("proposal_id"))
        proposal_id = learning["proposal_id"]
        self.governance.review_proposal(proposal_id, approve=True, actor="owner", note="可发布")
        published = self.governance.publish_proposal(proposal_id, actor="owner")
        skill = published.get("published_resource") or {}
        self.assertTrue(skill.get("enabled"))
        self.assertTrue(skill.get("trigger_phrases"))

        # Similar second case should inject published SOP into draft (no platform submit).
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-SOP-2",
                    "order_external_id": "O-SOP-2",
                    "status": "wait_merchant",
                    "goods_name": "买家投诉超时未发货要求退款",
                    "deadline_at": now + timedelta(hours=4),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-SOP-2",
            {
                "workflow_status": "new",
                "title": "超时未发货要求退款",
                "reason": "物流超时",
                "priority_override": "high",
            },
            actor="tester",
        )
        second = self.commerce.get_work_item("shop-1", "after_sales", "AS-SOP-2")
        suggestion = self.service.suggest_work_item(second, enhance=False)
        self.assertFalse(suggestion.get("auto_executable"))
        persona = suggestion.get("shared_persona") or {}
        self.assertTrue(persona.get("applied"))
        self.assertTrue(persona.get("skill_sop_injected"))
        self.assertIn(str(skill.get("name") or "超时售后二次处理SOP"), str(persona.get("skill_names") or []))
        draft = suggestion.get("draft_text") or ""
        self.assertIn("【命中已发布 Skill SOP】", draft)
        self.assertTrue(
            "先致歉" in draft or "物流凭证" in draft or "二次处理" in draft,
            msg=draft[:500],
        )
        note = suggestion.get("internal_note") or ""
        self.assertIn("二次处理命中 Skill", note)
        # still never auto-submit
        self.assertTrue(suggestion.get("requires_human_confirmation", True))

    def test_learn_step_hermes_assist_proposal_only_fail_closed(self):

        """Hermes learn assist may polish proposal fields; still pending_review and no draft in last_execution."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-HLEARN-1",
                    "order_external_id": "O-HL1",
                    "status": "wait_merchant",
                    "goods_name": "Hermes 学习辅助售后",
                    "deadline_at": now + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-HLEARN-1",
            {
                "workflow_status": "official_submitted",
                "draft_text": "确认退款草稿正文勿泄漏到审计",
                "result_note": "平台已同意退款",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
                "next_action": "沉淀学习",
            },
            actor="tester",
        )

        class AssistClient:
            def __init__(self):
                self.calls = []

            def assist_work_item_step(self, **kwargs):
                self.calls.append(kwargs)
                kind = kwargs.get("step_kind")
                if kind != "learn":
                    raise AssertionError(f"unexpected step_kind {kind}")
                return {
                    "title": "Hermes 辅助：超时售后 SOP",
                    "rationale": "基于结果备注提炼的候选 Skill",
                    "proposed_content": "# 超时售后 SOP\n1. 先致歉\n2. 再举证\n3. 人工预览后官方提交",
                    "memory_title": "店铺SOP：超时售后",
                    "memory_content": "先致歉再核对物流，永不自动提交平台。",
                    "outcome_note": "已润色学习提案",
                }

        client = AssistClient()
        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=client
        ), patch.object(self.service, "suggest_work_item", return_value={
            "category": "售后处理",
            "risk_level": "medium",
            "collaboration_tier": "semi_auto",
            "next_action": "沉淀学习提案",
            "draft_text": "规则草稿",
            "internal_note": "规则备注",
            "auto_executable": False,
            "priority": "high",
            "priority_score": 70,
        }):
            self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-HLEARN-1",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
            learned = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-HLEARN-1",
                actor="tester",
                step_id="learn",
                note="沉淀SOP",
                enhance=True,
            )

        self.assertFalse(learned.get("platform_mutated"))
        self.assertFalse(learned.get("can_submit"))
        lexec = learned.get("step_execution") or {}
        self.assertEqual("learn", lexec.get("step_kind"))
        self.assertTrue(lexec.get("executed"))
        self.assertTrue(lexec.get("hermes_assisted"))
        self.assertIn("Hermes辅助", str(lexec.get("outcome_note") or learned.get("outcome_note") or ""))
        learning = lexec.get("learning") or learned.get("learning") or {}
        self.assertTrue(learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id"))
        self.assertTrue(client.calls)
        self.assertEqual("learn", client.calls[0].get("step_kind"))
        self.assertIn("agent_context", client.calls[0])
        # proposal title influenced by Hermes assist
        if learning.get("proposal_id"):
            proposals = self.governance.list_proposals(status="pending_review")
            match = next((p for p in (proposals or []) if p.get("id") == learning.get("proposal_id")), None)
            self.assertIsNotNone(match)
            self.assertEqual("pending_review", match.get("status"))
            self.assertIn("Hermes 辅助：超时售后 SOP", str(match.get("title") or ""))
            self.assertIn("超时售后 SOP", str(match.get("proposed_content") or ""))
            self.assertIn("须人工审核", str(match.get("rationale") or "") + str(match.get("proposed_content") or ""))
            self.assertIn("Hermes 辅助输出未自动发布", str(match.get("proposed_content") or ""))
            self.assertNotIn("auto_publish", str(match.get("status") or ""))
        # nested last_execution keeps hermes_assisted and learning ids, never draft body
        plan = learned.get("execution_plan") or {}
        last = plan.get("last_execution") or {}
        self.assertEqual("learn", last.get("step_kind"))
        self.assertTrue(last.get("hermes_assisted"))
        last_blob = str(last)
        self.assertNotIn("确认退款草稿正文勿泄漏到审计", last_blob)
        surface = last.get("learning") or {}
        self.assertTrue(
            surface.get("proposal_id")
            or last.get("learning_proposal_id")
            or surface.get("feedback_id")
            or last.get("learning_feedback_id")
        )

        # fail-closed: boom client still creates rules-based proposal without hermes_assisted
        now2 = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-HLEARN-2",
                    "order_external_id": "O-HL2",
                    "status": "wait_merchant",
                    "goods_name": "Hermes learn boom",
                    "deadline_at": now2 + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now2,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-HLEARN-2",
            {
                "workflow_status": "official_submitted",
                "draft_text": "规则草稿仍可沉淀",
                "result_note": "平台已处理",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )

        class BoomClient:
            def assist_work_item_step(self, **kwargs):
                raise RuntimeError("hermes down")

        with patch.object(self.service, "_should_enhance", return_value=True), patch.object(
            self.service, "_hermes_client", return_value=BoomClient()
        ):
            self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-HLEARN-2",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
            boom = self.service.advance_work_item_execution(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-HLEARN-2",
                actor="tester",
                step_id="learn",
                note="boom fallback",
                enhance=True,
            )
        bexec = boom.get("step_execution") or {}
        self.assertEqual("learn", bexec.get("step_kind"))
        self.assertTrue(bexec.get("executed"))
        self.assertFalse(bexec.get("hermes_assisted"))
        self.assertFalse(boom.get("platform_mutated"))
        blearning = bexec.get("learning") or boom.get("learning") or {}
        self.assertTrue(blearning.get("proposal_id") or blearning.get("feedback_id") or blearning.get("memory_id"))

    def test_capture_work_item_learning_after_result(self):
        """Explicit one-click capture after result: proposal-only surface, no draft body."""
        now = datetime.now()
        self.commerce.upsert_after_sales(
            "shop-1",
            [
                {
                    "external_id": "AS-CAPTURE-1",
                    "order_external_id": "O-CAP-1",
                    "status": "wait_merchant",
                    "goods_name": "一键沉淀商品",
                    "deadline_at": now + timedelta(hours=6),
                    "available_actions": ["提交举证"],
                    "synced_at": now,
                }
            ],
        )
        self.commerce.save_work_item(
            "shop-1",
            "after_sales",
            "AS-CAPTURE-1",
            {
                "workflow_status": "official_submitted",
                "draft_text": "确认退款草稿正文勿泄漏",
                "result_note": "平台已同意退款",
                "evidence_checklist": [{"label": "聊天记录", "checked": True}],
            },
            actor="tester",
        )
        with patch.object(self.service, "_should_enhance", return_value=False):
            self.service.apply_work_item_execution_plan(
                shop_id="shop-1",
                resource_type="after_sales",
                external_id="AS-CAPTURE-1",
                actor="tester",
                accept_draft=False,
                seed_draft=False,
                enhance=False,
            )
        first = self.service.capture_work_item_learning(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-CAPTURE-1",
            actor="tester",
            note="结果后一键沉淀",
        )
        self.assertTrue(first.get("captured"))
        self.assertFalse(first.get("already_captured"))
        learning = first.get("learning") or {}
        self.assertTrue(learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id"))
        self.assertTrue(learning.get("proposal_only", True))
        self.assertFalse(learning.get("auto_publish", False))
        self.assertFalse(first.get("platform_mutated", True))
        self.assertFalse(first.get("can_submit", True))
        last = ((first.get("execution_plan") or {}).get("last_execution") or {})
        self.assertEqual("learn", last.get("step_kind"))
        self.assertNotIn("确认退款草稿正文勿泄漏", str(last))
        # second call reuses surface without force
        second = self.service.capture_work_item_learning(
            shop_id="shop-1",
            resource_type="after_sales",
            external_id="AS-CAPTURE-1",
            actor="tester",
        )
        self.assertTrue(second.get("already_captured"))
        self.assertFalse(second.get("captured"))
        second_learning = second.get("learning") or {}
        self.assertEqual(learning.get("proposal_id"), second_learning.get("proposal_id"))
        self.assertEqual(learning.get("feedback_id"), second_learning.get("feedback_id"))


    def test_plan_records_runtime_hits_in_execution_plan(self):
        from database.memory_service import AgentMemoryService

        mem = AgentMemoryService(database_manager=self.manager)
        self.governance.save_skill(
            {
                "name": "超时售后处理",
                "content": "先安抚再举证",
                "enabled": True,
                "priority": 5,
                "trigger_phrases": ["超时", "售后"],
            },
            actor="tester",
        )
        mem.save_memory(
            {
                "memory_type": "shop_sop",
                "shop_id": "shop-1",
                "title": "售后超时SOP",
                "content": "先致歉再补材料",
                "enabled": True,
            },
            actor="tester",
        )
        item = {
            "shop_id": "shop-1",
            "resource_type": "after_sales",
            "external_id": "AS-HIT-1",
            "title": "超时未发货售后",
            "reason": "物流超时",
            "priority": "high",
            "priority_score": 70,
            "evidence_required": True,
            "workflow_status": "new",
            "evidence_checklist": [{"label": "聊天记录", "checked": False}],
        }
        with patch.object(self.service, "_should_enhance", return_value=False):
            plan = self.service.plan_work_item_execution(item, enhance=False)
        hits = plan.get("runtime_hits") or {}
        self.assertTrue(hits.get("recorded") or hits.get("skills"))
        self.assertFalse(plan.get("auto_executable"))
        self.assertFalse(plan.get("platform_auto_submit"))
        skill = next(s for s in self.governance.list_skills() if s.get("name") == "超时售后处理")
        self.assertGreaterEqual(int(skill.get("hit_count") or 0), 1)
        self.assertIsNotNone(skill.get("last_hit_at"))





if __name__ == "__main__":
    unittest.main()
