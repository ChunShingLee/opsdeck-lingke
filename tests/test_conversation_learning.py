"""Conversation-center correction → feedback/proposal learning tests."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from config import config as app_config
from database.agent_governance_service import AgentGovernanceService
from database.db_manager import DatabaseManager


class ConversationCorrectionLearningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(str(Path(self.tmp.name) / "learn.db"))
        # Ensure learning path enabled for unit tests.
        self.config = SimpleNamespace(get=lambda key, default=None: True if key == "learning.enabled" else app_config.get(key, default))
        self.service = AgentGovernanceService(database_manager=self.db, config_obj=self.config)

    def tearDown(self):
        self.tmp.cleanup()

    def test_manual_correction_local_skill_proposal_is_pending_review(self):
        feedback = self.service.add_feedback(
            {
                "shop_id": "shop-9",
                "message_record_id": 101,
                "feedback_type": "manual_correction",
                "original_reply": "明天一定到",
                "corrected_reply": "我帮您查了物流，当前在转运中，预计1-2天到站。",
                "metadata": {"source": "conversation_center", "prior_status": "failed"},
            },
            actor="owner",
        )
        proposal = self.service.create_proposal(
            {
                "proposal_type": "skill",
                "title": "会话纠正沉淀：物流咨询",
                "rationale": "会话中心人工纠正",
                "current_content": "明天一定到",
                "proposed_content": "# skill\n推荐：查物流后回复",
                "evidence": [
                    {
                        "kind": "manual_correction",
                        "source": "conversation_center",
                        "feedback_id": feedback["id"],
                        "shop_id": "shop-9",
                    }
                ],
            },
            actor="conversation:owner",
        )
        self.assertEqual("pending_review", proposal["status"])
        self.assertEqual([], self.service.list_skills())
        self.assertEqual(feedback["id"], self.service.list_feedback()[0]["id"])

    def test_server_helper_records_feedback_and_proposal_for_failed_ai(self):
        from server import app as server_app

        row = {
            "id": 77,
            "shop_id": "shop-1",
            "buyer_uid": "buyer-1",
            "content": "什么时候发货？",
            "reply": "",
            "status": "failed",
            "handler": "ai_unavailable",
            "error_message": "llm_request_failed: 模型服务调用失败",
        }

        with patch.object(server_app, "AgentGovernanceService", return_value=self.service):
            # Helper imports AgentGovernanceService inside function; patch the class path used there.
            pass

        with patch("database.agent_governance_service.AgentGovernanceService", return_value=self.service):
            result = server_app._record_manual_reply_learning(
                row=row,
                corrected_reply="亲，今天下午会安排发货，发货后第一时间同步单号。",
                actor="owner",
                prior_status="failed",
                prior_handler="ai_unavailable",
                prior_reply="",
                prior_error=row["error_message"],
                inbound=row["content"],
            )

        self.assertIsNotNone(result.get("feedback_id"))
        self.assertIsNotNone(result.get("proposal_id"))
        self.assertEqual("pending_review", result.get("proposal_status"))
        proposals = self.service.list_proposals(status="pending_review")
        self.assertTrue(any(p["id"] == result["proposal_id"] for p in proposals))
        self.assertEqual([], self.service.list_skills())

    def test_server_helper_skips_pure_first_touch_human_reply(self):
        from server import app as server_app

        with patch("database.agent_governance_service.AgentGovernanceService", return_value=self.service):
            result = server_app._record_manual_reply_learning(
                row={"id": 1, "shop_id": "s", "buyer_uid": "b", "content": "你好"},
                corrected_reply="您好，有什么可以帮您",
                actor="owner",
                prior_status="received",
                prior_handler="",
                prior_reply="",
                prior_error="",
                inbound="你好",
            )
        self.assertEqual({}, result)
        self.assertEqual([], self.service.list_feedback())
