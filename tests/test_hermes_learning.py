import json
import unittest

from Agent.CustomerAgent.custom.hermes_learning import (
    HermesCapabilityClient,
    HermesLearningClient,
    HermesProposalError,
)


class _Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _limit=-1):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class HermesLearningClientTests(unittest.TestCase):
    def test_openai_compatible_response_is_normalized(self):
        calls = []

        def opener(request, timeout):
            calls.append((request, timeout))
            return _Response({
                "choices": [{
                    "message": {
                        "content": "```json\n{\"title\":\"客服知识建议\",\"rationale\":\"来自纠正\",\"current_content\":\"\",\"proposed_content\":\"新的回答规范\"}\n```"
                    }
                }]
            })

        client = HermesLearningClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        result = client.generate_proposal(
            proposal_type="knowledge",
            feedback=[{"id": 1, "corrected_reply": "先核对订单"}],
            runtime_context={"prompt": {}, "skills": []},
        )
        self.assertEqual("knowledge", result["proposal_type"])
        self.assertEqual("客服知识建议", result["title"])
        self.assertTrue(calls[0][0].full_url.endswith("/v1/chat/completions"))
        sent = json.loads(calls[0][0].data.decode("utf-8"))
        self.assertEqual("hermes-agent", sent["model"])
        self.assertIn("禁止自动发布", sent["messages"][0]["content"])

    def test_invalid_or_empty_hermes_output_is_rejected(self):
        client = HermesLearningClient(
            endpoint="http://localhost:8642/v1",
            model="hermes-agent",
            opener=lambda *_args, **_kwargs: _Response({"choices": [{"message": {"content": "not json"}}]}),
        )
        with self.assertRaises(HermesProposalError):
            client.generate_proposal(
                proposal_type="prompt",
                feedback=[{"id": 1, "corrected_reply": "纠正"}],
                runtime_context={},
            )



class HermesCapabilityClientTests(unittest.TestCase):
    def test_capability_client_forwards_agent_context(self):
        calls = []

        def opener(request, timeout=0):
            calls.append(request)
            return _Response({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "draft_text": "润色后草稿",
                            "internal_note": "note",
                            "collaboration_tier": "semi_auto",
                            "next_action": "人工确认",
                        }, ensure_ascii=False)
                    }
                }]
            })

        client = HermesCapabilityClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        agent_context = {
            "persona_summary": "Prompt:店铺 · Skills:1 · Memory:1",
            "prompt": {
                "name": "店铺标准客服",
                "tone": "专业",
                "role_prompt_excerpt": "礼貌回复",
            },
            "skills": [{
                "name": "超时售后安抚",
                "trigger_phrases": ["超时"],
                "content_excerpt": "先致歉",
            }],
            "memories": [{
                "memory_type": "shop_sop",
                "title": "超时口径",
                "content_excerpt": "先致歉再举证",
            }],
            "skills_text": "【本轮相关 Skill】",
            "memories_text": "【已审核/已启用的分层记忆】",
        }
        result = client.enhance_work_item_suggestion(
            item={"external_id": "AS-1", "title": "超时售后"},
            base_suggestion={"draft_text": "原始", "auto_executable": False},
            agent_context=agent_context,
        )
        self.assertEqual("润色后草稿", result.get("draft_text"))
        self.assertTrue(calls)
        sent = json.loads(calls[0].data.decode("utf-8"))
        system = sent["messages"][0]["content"]
        user = sent["messages"][1]["content"]
        self.assertIn("已审核 Prompt/Skill/分层记忆", system)
        self.assertIn("超时售后安抚", user)
        self.assertIn("超时口径", user)
        self.assertIn("店铺标准客服", user)


    def test_plan_governed_execution_forwards_context_and_schema(self):
        calls = []

        def opener(request, timeout=0):
            calls.append(request)
            return _Response({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "summary": "半自动处理超时售后",
                            "collaboration_tier": "semi_auto",
                            "next_operator_action": "人工确认后官方提交",
                            "draft_text": "草稿",
                            "steps": [
                                {
                                    "id": "verify",
                                    "title": "核验",
                                    "kind": "verify",
                                    "owner": "agent",
                                    "tool": "internal_check",
                                    "requires_confirmation": False,
                                },
                                {
                                    "id": "handoff",
                                    "title": "官方提交",
                                    "kind": "handoff",
                                    "owner": "agent",
                                    "tool": "official_handoff",
                                    "requires_confirmation": False,
                                },
                            ],
                        }, ensure_ascii=False)
                    }
                }]
            })

        client = HermesCapabilityClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        result = client.plan_governed_execution(
            item={"external_id": "AS-2", "resource_type": "after_sales"},
            base_plan={"summary": "base", "steps": []},
            agent_context={
                "persona_summary": "Prompt:店铺",
                "prompt": {"name": "店铺标准客服"},
                "skills": [{"name": "超时售后安抚", "content_excerpt": "先致歉"}],
                "memories": [{"title": "超时口径", "content_excerpt": "先致歉"}],
            },
        )
        self.assertEqual("半自动处理超时售后", result.get("summary"))
        sent = json.loads(calls[0].data.decode("utf-8"))
        system = sent["messages"][0]["content"]
        user = sent["messages"][1]["content"]
        self.assertIn("受控执行", system)
        self.assertIn("禁止建议自动提交", system)
        self.assertIn("超时售后安抚", user)
        self.assertIn("店铺标准客服", user)

    def test_safe_agent_context_handles_none(self):
        safe = HermesCapabilityClient._safe_agent_context(None)
        self.assertEqual("default-rules", safe.get("persona_summary"))
        self.assertEqual([], safe.get("skills"))
        self.assertEqual([], safe.get("memories"))


    def test_assist_work_item_step_verify_forwards_context_and_schema(self):
        calls = []

        def opener(request, timeout=0):
            calls.append(request)
            return _Response({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "outcome_note": "Hermes 核验补充",
                            "next_action": "补齐物流凭证后再预览",
                            "internal_note_append": "注意运单号一致性",
                            "readiness": "partial",
                        }, ensure_ascii=False)
                    }
                }]
            })

        client = HermesCapabilityClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        agent_context = {
            "persona_summary": "Prompt:店铺 · Skills:1 · Memory:1",
            "prompt": {"name": "店铺标准客服", "tone": "专业"},
            "skills": [{"name": "超时售后安抚", "content_excerpt": "先致歉"}],
            "memories": [{"title": "超时口径", "content_excerpt": "先致歉再举证"}],
        }
        result = client.assist_work_item_step(
            step_kind="verify",
            item={
                "external_id": "AS-V1",
                "resource_type": "after_sales",
                "title": "超时售后",
                "draft_text": "请补充证据",
                "evidence_checklist": [{"label": "物流凭证", "checked": False}],
            },
            base_result={
                "readiness": "blocked_evidence",
                "outcome_note": "缺物流凭证",
                "next_action": "先补齐举证",
            },
            agent_context=agent_context,
        )
        self.assertEqual("partial", result.get("readiness"))
        self.assertEqual("Hermes 核验补充", result.get("outcome_note"))
        sent = json.loads(calls[0].data.decode("utf-8"))
        system = sent["messages"][0]["content"]
        user = sent["messages"][1]["content"]
        self.assertIn("Deep Hermes 执行助手", system)
        self.assertIn("verify", system)
        self.assertIn("绝不提交平台", system)
        self.assertIn("超时售后安抚", user)
        self.assertIn("超时口径", user)
        self.assertIn("blocked_evidence", user)
        self.assertIn("AS-V1", user)

    def test_assist_work_item_step_draft_and_rejects_unknown_kind(self):
        calls = []

        def opener(request, timeout=0):
            calls.append(request)
            return _Response({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "draft_text": "润色后的内部草稿",
                            "next_action": "人工预览确认",
                            "internal_note": "Hermes 已润色",
                            "outcome_note": "草稿已增强",
                        }, ensure_ascii=False)
                    }
                }]
            })

        client = HermesCapabilityClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        result = client.assist_work_item_step(
            step_kind="draft",
            item={"external_id": "AS-D1", "draft_text": "原始草稿"},
            base_result={"draft_text": "原始草稿", "next_action": "确认"},
            agent_context={"prompt": {"name": "店铺标准客服"}, "skills": [], "memories": []},
        )
        self.assertEqual("润色后的内部草稿", result.get("draft_text"))
        sent = json.loads(calls[0].data.decode("utf-8"))
        system = sent["messages"][0]["content"]
        self.assertIn("draft", system)
        self.assertIn("禁止 auto_publish", system)

        with self.assertRaises(HermesProposalError):
            client.assist_work_item_step(
                step_kind="handoff",
                item={"external_id": "AS-X"},
                base_result={},
            )

    def test_assist_work_item_step_learn_schema_and_rejects_handoff(self):
        calls = []

        def opener(request, timeout=0):
            calls.append(request)
            return _Response({
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "title": "Hermes 润色后的学习提案标题",
                            "rationale": "基于结果备注提炼 SOP 候选",
                            "proposed_content": "# 超时售后 SOP\n先致歉再举证",
                            "memory_title": "店铺SOP：超时售后安抚",
                            "memory_content": "先致歉，再核对物流凭证，再内部预览。",
                            "outcome_note": "已生成 proposal-only 学习候选",
                        }, ensure_ascii=False)
                    }
                }]
            })

        client = HermesCapabilityClient(
            endpoint="http://127.0.0.1:8642/v1",
            model="hermes-agent",
            opener=opener,
        )
        result = client.assist_work_item_step(
            step_kind="learn",
            item={
                "external_id": "AS-L1",
                "resource_type": "after_sales",
                "title": "超时售后",
                "draft_text": "内部草稿：请补充物流凭证",
                "result_note": "平台已同意退款",
            },
            base_result={
                "source_kind": "workbench_advance_learn",
                "proposal_only": True,
                "auto_publish": False,
                "platform_mutated": False,
            },
            agent_context={
                "persona_summary": "Prompt:店铺标准客服",
                "prompt": {"name": "店铺标准客服"},
                "skills": [{"name": "超时售后安抚", "content_excerpt": "先致歉"}],
                "memories": [],
            },
        )
        self.assertEqual("Hermes 润色后的学习提案标题", result.get("title"))
        self.assertIn("SOP", result.get("proposed_content") or "")
        self.assertEqual("店铺SOP：超时售后安抚", result.get("memory_title"))
        sent = json.loads(calls[0].data.decode("utf-8"))
        system = sent["messages"][0]["content"]
        user = sent["messages"][1]["content"]
        self.assertIn("Deep Hermes 执行助手", system)
        self.assertIn("learn", system)
        self.assertIn("pending_review", system)
        self.assertIn("禁止 auto_publish", system)
        self.assertIn("trigger_phrases", system)
        self.assertIn("AS-L1", user)
        self.assertIn("平台已同意退款", user)
        self.assertIn("超时售后安抚", user)

        with self.assertRaises(HermesProposalError):
            client.assist_work_item_step(
                step_kind="handoff",
                item={"external_id": "AS-X"},
                base_result={},
            )




if __name__ == "__main__":
    unittest.main()
