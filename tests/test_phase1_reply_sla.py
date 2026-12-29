import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from Agent.CustomerAgent.custom.agent_config import AgentConfig
from Message.handlers.ai_handler import AIReplyHandler
from Message.handlers.instant_reply_handler import InstantReplyHandler
from Message.handlers.sensitive_word_handler import SensitiveWordInboundHandler
from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
from database.db_manager import DatabaseManager
from database.models import MessageRecord
from database.operations_service import OperationsService


def _context(msg_id="message-1", buyer="buyer-1"):
    return Context(
        type=ContextType.TEXT,
        content="请问什么时候发货？",
        channel_type=ChannelType.PINDUODUO,
        kwargs=PinduoduoKwargs(
            msg_id=msg_id,
            shop_id="shop-1",
            user_id="account-1",
            from_uid=buyer,
            nickname="买家",
        ),
    )


def _metadata(*, queued_at=None):
    return {
        "shop_id": "shop-1",
        "user_id": "account-1",
        "from_uid": "buyer-1",
        "timestamp": time.time() if queued_at is None else queued_at,
    }


class ReplyBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_expired_queue_budget_skips_bot_and_transfers_to_manual(self):
        bot = SimpleNamespace(async_reply=AsyncMock())
        handler = AIReplyHandler(bot=bot)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()

        with patch(
            "database.operations_service.operations_service.mark_result"
        ) as mark_result, patch(
            "database.operations_service.operations_service.create_alert"
        ) as create_alert:
            handled = await handler.handle(
                _context(),
                _metadata(queued_at=time.time() - 181),
            )

        self.assertTrue(handled)
        bot.async_reply.assert_not_awaited()
        handler._send_reply.assert_not_awaited()
        result = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", result["handler"])
        self.assertEqual("transferred", result["status"])
        self.assertTrue(result["success"])
        self.assertTrue(result["transferred"])
        self.assertIn("reply_budget_exhausted", result["error_message"])
        create_alert.assert_called_once()

    def test_reply_budget_is_hard_capped_at_180_seconds(self):
        config = AgentConfig(
            backend="builtin",
            api_key="key",
            model_name="model",
            reply_timeout_seconds=999,
        )

        self.assertEqual(180, config.hard_reply_timeout_seconds)
        self.assertTrue(config.validate())
        self.assertEqual(180, config.reply_timeout_seconds)

    async def test_automatic_senders_disable_retries_relogin_and_bound_request(self):
        sender = Mock()
        sender.send_text.return_value = {"success": True}
        sender_cls = Mock(return_value=sender)

        with patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage",
            sender_cls,
        ):
            ai_handler = AIReplyHandler(bot=SimpleNamespace())
            with patch.object(ai_handler, "_remaining_budget_seconds", return_value=10), patch.object(
                ai_handler, "_send_timeout_seconds", return_value=7
            ):
                ai_sent = await ai_handler._send_reply(
                    _context(), "完整回复", _metadata()
                )

        self.assertTrue(ai_sent)
        sender_cls.assert_called_once_with(
            "shop-1",
            "account-1",
            max_retries=0,
            allow_relogin=False,
        )
        sender.send_text.assert_called_once_with(
            "buyer-1", "完整回复", timeout=7
        )

        instant_sender = Mock()
        instant_sender.send_text.return_value = {"success": True}
        instant_sender_cls = Mock(return_value=instant_sender)
        with patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage",
            instant_sender_cls,
        ):
            instant_handler = InstantReplyHandler()
            with patch.object(
                instant_handler, "_remaining_budget_seconds", return_value=10
            ), patch.object(
                instant_handler, "_send_timeout_seconds", return_value=6
            ):
                instant_sent = await instant_handler._send(
                    _context(), _metadata(), "欢迎语"
                )

        self.assertTrue(instant_sent)
        instant_sender_cls.assert_called_once_with(
            "shop-1",
            "account-1",
            max_retries=0,
            allow_relogin=False,
        )
        instant_sender.send_text.assert_called_once_with(
            "buyer-1", "欢迎语", timeout=6
        )

        near_deadline_ai_sender = Mock()
        with patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage",
            near_deadline_ai_sender,
        ):
            with patch.object(
                ai_handler,
                "_remaining_budget_seconds",
                return_value=0.5,
            ):
                ai_sent = await ai_handler._send_reply(
                    _context(), "不应启动发送", _metadata()
                )

        self.assertFalse(ai_sent)
        near_deadline_ai_sender.assert_not_called()

        near_deadline_instant_sender = Mock()
        with patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage",
            near_deadline_instant_sender,
        ):
            with patch.object(
                instant_handler,
                "_remaining_budget_seconds",
                return_value=0.5,
            ):
                instant_sent = await instant_handler._send(
                    _context(), _metadata(), "不应启动欢迎语发送"
                )

        self.assertFalse(instant_sent)
        near_deadline_instant_sender.assert_not_called()


class ReplyMetricTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(str(Path(self.tmp.name) / "ops.db"))
        self.db_patch = patch("database.operations_service.db_manager", self.db)
        self.db_patch.start()
        self.service = OperationsService()

    def tearDown(self):
        self.db_patch.stop()
        self.tmp.cleanup()

    def _record(self, msg_id, buyer):
        context = _context(msg_id=msg_id, buyer=buyer)
        self.assertIsNotNone(self.service.record_inbound(context))
        return context

    def _row(self, msg_id):
        with self.db.session_scope() as session:
            row = (
                session.query(MessageRecord)
                .filter(MessageRecord.source_message_id == msg_id)
                .one()
            )
            return {
                "outbound_content": row.outbound_content,
                "status": row.status,
                "success": row.success,
                "transferred": row.transferred,
                "replied_at": row.replied_at,
                "response_time_ms": row.response_time_ms,
            }

    async def test_instant_reply_success_records_first_response(self):
        context = self._record("instant-1", "buyer-instant")
        handler = InstantReplyHandler()
        handler._send = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()

        with patch.object(handler, "_is_enabled", return_value=True), patch.object(
            handler, "_should_greet", return_value=True
        ), patch.object(handler, "_get_message", return_value="您好，正在为您查询。"), patch(
            "database.operations_service.operations_service", self.service
        ):
            consumed = await handler.handle(context, _metadata())

        self.assertFalse(consumed)
        row = self._row("instant-1")
        self.assertEqual("replied", row["status"])
        self.assertTrue(row["success"])
        self.assertEqual("您好，正在为您查询。", row["outbound_content"])
        self.assertIsNotNone(row["replied_at"])
        self.assertIsNotNone(row["response_time_ms"])

    def test_final_ai_reply_does_not_overwrite_first_response_timestamp(self):
        context = self._record("two-stage-1", "buyer-two-stage")
        self.assertTrue(
            self.service.mark_first_response(
                context,
                handler="instant_reply",
                outbound_content="欢迎语",
            )
        )
        first = self._row("two-stage-1")

        time.sleep(0.01)
        self.assertTrue(
            self.service.mark_result(
                context,
                handler="ai",
                status="replied",
                success=True,
                outbound_content="完整 AI 回复",
            )
        )
        final = self._row("two-stage-1")

        self.assertEqual(first["replied_at"], final["replied_at"])
        self.assertEqual(first["response_time_ms"], final["response_time_ms"])
        self.assertEqual("完整 AI 回复", final["outbound_content"])

    def test_failed_and_transferred_results_do_not_fake_first_response(self):
        failed = self._record("failed-1", "buyer-failed")
        transferred = self._record("transferred-1", "buyer-transferred")

        self.assertTrue(
            self.service.mark_result(
                failed,
                handler="ai_handoff",
                status="failed",
                success=False,
                error_message="llm_request_failed",
            )
        )
        self.assertTrue(
            self.service.mark_result(
                transferred,
                handler="ai_handoff",
                status="transferred",
                success=True,
                transferred=True,
                error_message="reply_timeout",
            )
        )

        for msg_id in ("failed-1", "transferred-1"):
            row = self._row(msg_id)
            self.assertIsNone(row["replied_at"])
            self.assertIsNone(row["response_time_ms"])

    def test_sla_denominator_includes_unreplied_and_reports_percentiles(self):
        now = datetime.now()
        with self.db.session_scope() as session:
            session.add_all(
                [
                    MessageRecord(
                        shop_raw_id="shop-1",
                        source_message_id="metric-1",
                        status="replied",
                        success=True,
                        received_at=now - timedelta(minutes=10),
                        replied_at=now - timedelta(minutes=9, seconds=59),
                        response_time_ms=1_000,
                    ),
                    MessageRecord(
                        shop_raw_id="shop-1",
                        source_message_id="metric-2",
                        status="replied",
                        success=True,
                        received_at=now - timedelta(minutes=9),
                        replied_at=now - timedelta(minutes=6),
                        response_time_ms=180_000,
                    ),
                    MessageRecord(
                        shop_raw_id="shop-1",
                        source_message_id="metric-3",
                        status="replied",
                        success=True,
                        received_at=now - timedelta(minutes=8),
                        replied_at=now - timedelta(minutes=4, seconds=40),
                        response_time_ms=200_000,
                    ),
                    MessageRecord(
                        shop_raw_id="shop-1",
                        source_message_id="metric-4",
                        status="received",
                        received_at=now - timedelta(minutes=1),
                    ),
                ]
            )

        summary = self.service.summary(days=1, shop_id="shop-1")

        self.assertEqual(4, summary["inbound"])
        self.assertEqual(3, summary["replied"])
        self.assertEqual(75.0, summary["reply_rate"])
        # Only 2/4 inbound messages met the three-minute target.
        self.assertEqual(50.0, summary["three_min_rate"])
        self.assertEqual(180_000, summary["response_p50_ms"])
        self.assertEqual(200_000, summary["response_p90_ms"])
        self.assertEqual(200_000, summary["max_response_ms"])


class HandlerOrderTests(unittest.TestCase):
    def test_instant_reply_runs_before_keyword_and_ai(self):
        import Message

        keyword = object()
        with patch.object(Message, "_get_keyword_handler", return_value=keyword):
            handlers = Message.handler_chain(
                use_ai=True,
                bot=SimpleNamespace(),
            )

        self.assertIsInstance(handlers[0], InstantReplyHandler)
        self.assertIs(keyword, handlers[1])
        # 敏感词入站检测（只记录不消费）排在 AI 处理器之前
        self.assertIsInstance(handlers[2], SensitiveWordInboundHandler)
        self.assertIsInstance(handlers[3], AIReplyHandler)


if __name__ == "__main__":
    unittest.main()
