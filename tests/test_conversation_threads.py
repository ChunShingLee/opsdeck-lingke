"""智能会话：线程聚合、单会话历史与买家画像单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from database.db_manager import DatabaseManager
from database.models import MessageRecord
from database.operations_service import OperationsService


class ConversationThreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(str(Path(self.tmp.name) / "ops.db"))
        self.patcher = patch("database.operations_service.db_manager", self.db)
        self.patcher.start()
        self.service = OperationsService()
        self.now = datetime.now()
        with self.db.session_scope() as session:
            session.add_all([
                # 买家 u1：两天前咨询过一次（历史），刚才又来一条且 AI 失败
                MessageRecord(
                    shop_raw_id="shop-1", buyer_uid="u1", buyer_nickname="小雨滴",
                    inbound_content="什么时候发货", outbound_content="今天为您安排发出",
                    status="replied", handler="ai", success=True,
                    received_at=self.now - timedelta(days=2),
                ),
                MessageRecord(
                    shop_raw_id="shop-1", buyer_uid="u1", buyer_nickname="小雨滴",
                    inbound_content="可以改一下收货地址吗",
                    status="failed", handler="ai_unavailable", success=False,
                    received_at=self.now - timedelta(minutes=5),
                ),
                # 买家 u2：最新一条待处理
                MessageRecord(
                    shop_raw_id="shop-1", buyer_uid="u2", buyer_nickname="老王",
                    inbound_content="怎么申请退款",
                    status="received",
                    received_at=self.now - timedelta(minutes=1),
                ),
            ])

    def tearDown(self):
        self.patcher.stop()
        self.tmp.cleanup()

    def test_threads_merge_history_by_buyer(self):
        threads = self.service.conversation_threads()
        self.assertEqual(2, len(threads))
        # 最新消息的买家排在最前
        self.assertEqual("u2", threads[0]["buyer_uid"])
        u1 = next(t for t in threads if t["buyer_uid"] == "u1")
        # 两天前的历史咨询与今天的新消息归并进同一线程
        self.assertEqual(2, u1["message_count"])
        self.assertEqual(1, u1["attention_count"])
        self.assertEqual("failed", u1["last_status"])
        self.assertEqual("小雨滴", u1["buyer"])
        self.assertLess(u1["first_received_at"], u1["last_received_at"])

    def test_thread_messages_ascending_include_history(self):
        rows = self.service.conversation_messages("shop-1", "u1")
        self.assertEqual(2, len(rows))
        self.assertEqual("什么时候发货", rows[0]["content"])
        self.assertEqual("可以改一下收货地址吗", rows[1]["content"])
        self.assertLess(rows[0]["received_at"], rows[1]["received_at"])

    def test_buyer_profile_counts(self):
        profile = self.service.buyer_profile("shop-1", "u1")
        self.assertEqual("小雨滴", profile["buyer"])
        self.assertEqual(2, profile["total_messages"])
        self.assertEqual(1, profile["today_messages"])
        self.assertEqual(1, profile["ai_replied"])
        self.assertEqual(1, profile["pending"])
        self.assertEqual(0, profile["transferred"])

    def test_unknown_buyer_returns_empty_profile(self):
        self.assertEqual({}, self.service.buyer_profile("shop-1", "nobody"))


if __name__ == "__main__":
    unittest.main()
