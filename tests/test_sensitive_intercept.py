"""敏感词/违规拦截链路测试：AI 回复发送前阻断 + 买家入站检测记录。

覆盖：
1. AI 草稿命中敏感词 -> 阻断发送（_send_reply 不被调用）、复用 ai_handoff 转人工、
   record_hits 以 outbound/blocked 写入审计。
2. 正常 AI 回复 -> 照常发送。
3. 买家入站消息命中 -> 记录审计但不消费消息（返回 False，消息继续流转）。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.di_container import container
from core.sensitive_word.service import ACTION_BLOCKED, ACTION_DETECTED, sensitive_word_service
from database.db_manager import DatabaseManager
from database.models import AuditLog


class MemoryCredentialStore:
    def new_reference(self): return "sensitive-intercept-ref"
    def put(self, reference, credentials): pass
    def get(self, reference): raise RuntimeError("not needed")
    def delete(self, reference): pass
    def exists(self, reference): return False


class _AsyncBot:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def async_reply(self, query, context):
        if self.error:
            raise self.error
        if isinstance(self.result, str):
            from bridge.reply import Reply, ReplyType
            return Reply(ReplyType.TEXT, self.result)
        return self.result


class SensitiveWordInterceptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "intercept.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        container.register_singleton(DatabaseManager, instance=self.manager)
        container._singletons.pop("DatabaseManager", None)

        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        self.context = Context(
            type=ContextType.TEXT,
            content="请问什么时候发货？",
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(
                msg_id="message-1",
                shop_id="shop-1",
                user_id="account-1",
                from_uid="buyer-1",
            ),
        )
        self.metadata = {
            "shop_id": "shop-1",
            "user_id": "account-1",
            "from_uid": "buyer-1",
        }

    def tearDown(self):
        self.temp.cleanup()

    async def _run_handler(self, reply):
        from Message.handlers.ai_handler import AIReplyHandler
        from database.operations_service import operations_service

        handler = AIReplyHandler(bot=_AsyncBot(result=reply))
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()
        with patch.object(operations_service, "mark_result") as mark_result, patch.object(
            operations_service, "create_alert"
        ) as create_alert, patch.object(
            sensitive_word_service, "record_hits", wraps=sensitive_word_service.record_hits
        ) as record_hits:
            handled = await handler.handle(self.context, self.metadata)
        return handler, mark_result, create_alert, record_hits, handled

    async def test_sensitive_reply_blocked_before_send_and_handed_off(self):
        reply = "您可以加我微信 V我，我们线下聊。"
        handler, mark_result, create_alert, record_hits, handled = await self._run_handler(reply)

        self.assertTrue(handled)
        # 发送前拦截：_send_reply 绝不能被执行
        handler._send_reply.assert_not_awaited()
        # 复用 ai_handoff 转人工
        mark_result.assert_called_once()
        kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", kwargs["handler"])
        self.assertEqual("transferred", kwargs["status"])
        self.assertTrue(kwargs["success"])
        self.assertTrue(kwargs["transferred"])
        self.assertIsNone(kwargs["outbound_content"])
        # 告警类型为合规拦截
        create_alert.assert_called_once()
        self.assertEqual("shop-1", create_alert.call_args.kwargs["shop_id"])
        # 审计写入 outbound + blocked
        record_hits.assert_called_once()
        self.assertEqual("outbound", record_hits.call_args.kwargs["direction"])
        self.assertEqual(ACTION_BLOCKED, record_hits.call_args.kwargs["action"])
        # audit_logs 落库：含原文与命中规则
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        detail = json.loads(rows[0].detail)
        self.assertEqual(reply, detail["original_text"])
        self.assertTrue(detail["rule_ids"])

    async def test_sensitive_inbound_message_recorded_but_keeps_flowing(self):
        from Message.handlers.sensitive_word_handler import SensitiveWordInboundHandler

        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        inbound = Context(
            type=ContextType.TEXT,
            content="老板加个微信呗",
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(
                msg_id="inbound-1",
                shop_id="shop-1",
                user_id="account-1",
                from_uid="buyer-1",
            ),
        )
        handler = SensitiveWordInboundHandler()
        with patch.object(
            sensitive_word_service, "record_hits", wraps=sensitive_word_service.record_hits
        ) as record_hits:
            handled = await handler.handle(inbound, self.metadata)

        # 不消费消息：返回 False，让后续处理器继续
        self.assertFalse(handled)
        record_hits.assert_called_once()
        self.assertEqual("inbound", record_hits.call_args.kwargs["direction"])
        self.assertEqual(ACTION_DETECTED, record_hits.call_args.kwargs["action"])
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        detail = json.loads(rows[0].detail)
        self.assertEqual("inbound", detail["direction"])
        self.assertEqual("老板加个微信呗", detail["original_text"])

    async def test_inbound_handler_ignores_non_text(self):
        from Message.handlers.sensitive_word_handler import SensitiveWordInboundHandler

        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        image_ctx = Context(
            type=ContextType.IMAGE,
            content=None,
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(msg_id="img-1", shop_id="shop-1"),
        )
        handler = SensitiveWordInboundHandler()
        self.assertFalse(handler.can_handle(image_ctx))
        handled = await handler.handle(image_ctx, self.metadata)
        self.assertFalse(handled)
        with self.manager.session_scope() as session:
            self.assertEqual(0, session.query(AuditLog).count())

    async def test_normal_reply_still_sends(self):
        from database.operations_service import operations_service

        reply = "您好，订单会按页面承诺时效发出。"
        handler = AIReplyHandlerFixture().build(reply)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()
        with patch.object(operations_service, "mark_result") as mark_result, patch.object(
            operations_service, "create_alert"
        ) as create_alert:
            handled = await handler.handle(self.context, self.metadata)
        self.assertTrue(handled)
        handler._send_reply.assert_awaited_once_with(self.context, reply, self.metadata)
        mark_result.assert_called_once()
        self.assertEqual("ai", mark_result.call_args.kwargs["handler"])
        self.assertEqual("replied", mark_result.call_args.kwargs["status"])
        create_alert.assert_not_called()
        with self.manager.session_scope() as session:
            self.assertEqual(0, session.query(AuditLog).count())


class AIReplyHandlerFixture:
    """小工具：构造 AIReplyHandler 实例（避免在测试方法里重复导入）。"""

    def build(self, reply):
        from Message.handlers.ai_handler import AIReplyHandler
        return AIReplyHandler(bot=_AsyncBot(result=reply))


if __name__ == "__main__":
    unittest.main()
