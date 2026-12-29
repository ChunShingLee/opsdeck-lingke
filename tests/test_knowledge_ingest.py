"""Tests for knowledge corpus ingest -> learning proposals."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from database.agent_governance_service import AgentGovernanceService
from database.db_manager import DatabaseManager
from database.knowledge_ingest_service import KnowledgeIngestService
from database.knowledge_service import KnowledgeService


class _Config:
    def __init__(self, base: Path):
        self.vault = base / "vault"
        self.values = {
            "llm.api_key": "test-key",
            "llm.api_base": "https://example.test/v1",
            "llm.model_name": "test-model",
            "learning.enabled": True,
            "obsidian": {
                "enabled": True,
                "vault_path": str(self.vault),
                "root": "PDD客服",
            },
            "obsidian.enabled": True,
            "obsidian.vault_path": str(self.vault),
            "obsidian.root": "PDD客服",
        }

    def get(self, key, default=None):
        if key in self.values:
            return self.values.get(key, default)
        # dotted fallback
        return self.values.get(key, default)


class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class KnowledgeIngestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        (base / "vault" / "PDD客服").mkdir(parents=True)
        self.database = DatabaseManager(
            str(base / "ops.db"),
            credential_store=object(),
            migrate_legacy_credentials=False,
        )
        self.database.add_shop("pinduoduo", "shop-1", "测试店", "")
        self.config = _Config(base)
        self.governance = AgentGovernanceService(
            database_manager=self.database,
            config_obj=self.config,
        )
        self.knowledge = KnowledgeService(
            config_obj=self.config,
            database_manager=self.database,
        )

    def tearDown(self):
        self.database.engine.dispose()
        self.temp.cleanup()

    def _service(self, llm_payload) -> KnowledgeIngestService:
        return KnowledgeIngestService(
            config_obj=self.config,
            governance=self.governance,
            llm_client=FakeLLM(llm_payload),
        )

    def test_rejects_empty_and_bad_extension(self):
        service = self._service("[]")
        with self.assertRaisesRegex(ValueError, "至少"):
            service.ingest_files(shop_id="shop-1", files=[], actor="owner")
        job = service.ingest_files(
            shop_id="shop-1",
            files=[{"filename": "x.exe", "content": b"MZ", "content_type": ""}],
            actor="owner",
        )
        self.assertEqual("failed", job["status"])
        self.assertIn("不支持的文件类型", job.get("error") or "")

    def test_text_file_creates_pending_proposals(self):
        payload = json.dumps(
            {
                "items": [
                    {
                        "title": "发货时效话术",
                        "content": "亲，正常情况 48 小时内发货，物流可在订单页查询。",
                        "tags": ["物流", "发货"],
                        "scenario": "发货咨询",
                    },
                    {
                        "title": "退款申请话术",
                        "content": "请先说明退款原因并提供订单号，我们按平台规则协助处理。",
                        "tags": ["售后"],
                        "scenario": "退款",
                    },
                ]
            },
            ensure_ascii=False,
        )
        service = self._service(payload)
        job = service.ingest_files(
            shop_id="shop-1",
            files=[
                {
                    "filename": "faq.txt",
                    "content": "买家问多久发货？答：48小时内。\n退款怎么办？先核对订单。".encode("utf-8"),
                    "content_type": "text/plain",
                }
            ],
            actor="owner",
            instructions="整理成标准客服话术",
        )
        self.assertEqual("completed", job["status"], job)
        self.assertEqual(2, len(job["proposal_ids"]))
        proposals = self.governance.list_proposals()
        self.assertEqual(2, len(proposals))
        self.assertTrue(all(p["status"] == "pending_review" for p in proposals))
        self.assertTrue(all(p["proposal_type"] == "knowledge" for p in proposals))
        evidence = proposals[0]["evidence"][0]
        self.assertEqual("corpus_ingest", evidence["source"])
        self.assertEqual("shop-1", evidence["shop_id"])
        self.assertFalse(evidence["enabled_on_publish"])

    def test_url_rejects_localhost_and_bad_scheme(self):
        service = self._service("[]")
        job = service.ingest_url(shop_id="shop-1", url="file:///etc/passwd", actor="owner")
        self.assertEqual("failed", job["status"])
        self.assertIn("http", (job.get("error") or "").lower())

        job2 = service.ingest_url(shop_id="shop-1", url="http://127.0.0.1/secret", actor="owner")
        self.assertEqual("failed", job2["status"])
        self.assertIn("本机", job2.get("error") or "")

    def test_publish_approved_knowledge_as_disabled_cs_draft(self):
        payload = json.dumps(
            {
                "items": [
                    {
                        "title": "优惠券使用说明",
                        "content": "优惠券需在有效期内下单使用，不可与部分活动叠加。",
                        "tags": ["优惠券"],
                        "scenario": "优惠",
                    }
                ]
            },
            ensure_ascii=False,
        )
        service = self._service(payload)
        job = service.ingest_files(
            shop_id="shop-1",
            files=[
                {
                    "filename": "coupon.md",
                    "content": b"# coupon\nvalid period",
                    "content_type": "text/markdown",
                }
            ],
            actor="owner",
        )
        self.assertEqual("completed", job["status"], job)
        proposal_id = job["proposal_ids"][0]
        self.governance.review_proposal(proposal_id, approve=True, actor="owner", note="ok")
        published = self.governance.publish_proposal(proposal_id, actor="owner")
        self.assertEqual("published", published["status"])
        resource = published["published_resource"]
        self.assertFalse(bool(resource.get("enabled")))
        rows = self.knowledge.list_customer_service_with_disabled("shop-1")
        titles = [getattr(row, "title", "") for row in rows]
        self.assertTrue(any("优惠券" in title for title in titles))
        match = next(row for row in rows if "优惠券" in (row.title or ""))
        self.assertFalse(bool(match.enabled))


if __name__ == "__main__":
    unittest.main()
