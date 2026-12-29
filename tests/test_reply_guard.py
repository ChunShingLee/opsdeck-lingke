"""回复守卫（内部指令/思考泄漏拦截）测试。

覆盖：
1. 纯函数层：<think> 标签（大小写/属性/未闭合）剥离与识别；指令性措辞兜底检测；
   正常话术放行。
2. 处置层：AI 回复含 <think> 或指令措辞 -> 阻断发送（_send_reply 不被调用）、
   复用 ai_handoff 转人工、record_blocked 以 internal_text_blocked 写入审计
   （含命中规则与原文）。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.di_container import container
from core.reply_guard import (
    detect_internal_text,
    has_think_tag,
    strip_think_tags,
)
from database.db_manager import DatabaseManager
from database.models import AuditLog


class MemoryCredentialStore:
    def new_reference(self): return "reply-guard-ref"
    def put(self, reference, credentials): pass
    def get(self, reference): raise RuntimeError("not needed")
    def delete(self, reference): pass
    def exists(self, reference): return False


class _AsyncBot:
    def __init__(self, result):
        self.result = result
        self.last_query = None

    async def async_reply(self, query, context):
        from bridge.reply import Reply, ReplyType
        self.last_query = query
        return Reply(ReplyType.TEXT, self.result)


class ReplyGuardPureTests(unittest.TestCase):
    """检测层纯函数：不依赖 DB / 消息系统。"""

    def test_think_block_detected_and_stripped(self):
        leaked = (
            "<think>用户发送了图片但我看不懂。根据要求，无法识别表情/GIF 时要礼貌说明，"
            "这里应该同样处理。</think>亲，这张图片我这边暂时看不清具体意思～"
        )
        result = detect_internal_text(leaked)
        self.assertTrue(result.blocked)
        self.assertTrue(result.has_think_tag)
        self.assertEqual("think_tag", result.reason)
        self.assertNotIn("<think>", result.stripped)
        self.assertIn("亲，这张图片我这边暂时看不清具体意思", result.stripped)

    def test_think_variants_are_caught(self):
        for raw in (
            "<THINK>内部思考</THINK>你好",
            "< think >内部思考</think>你好",
            "<think lang=\"zh\">内部思考</think>你好",
            "<think>未闭合的思考内容",
        ):
            self.assertTrue(has_think_tag(raw), raw)
            self.assertTrue(detect_internal_text(raw).blocked, raw)

    def test_instruction_phrase_is_blocked(self):
        for raw in (
            "请用温和、自然的客服口吻回复：\"亲，您好\"",
            "根据要求，无法识别表情时需要礼貌说明。",
            "回复：'亲，您想咨询什么呢'",
            "这里应该同样处理，回复引号话术。",
            "请回复这句话：亲，您好。",
            "不得沉默、报错或说模型故障。",
            "内部指令：回复这句话术。",
        ):
            result = detect_internal_text(raw)
            self.assertTrue(result.blocked, raw)
            self.assertNotEqual("think_tag", result.reason, raw)
            self.assertTrue(result.matched_phrases, raw)

    def test_normal_reply_passes(self):
        for raw in (
            "亲，这款商品适合3岁以上宝宝玩～",
            "您好，订单会按页面承诺时效发出。",
            "抱歉！请发订单号，我按售后给您处理。",
            "可以的，支持7天无理由退换货。",
            "亲，这个表情我这边暂时看不清具体意思～您想咨询商品、发货还是售后呢？",
        ):
            result = detect_internal_text(raw)
            self.assertFalse(result.blocked, raw)
            self.assertEqual(raw, result.stripped, raw)

    def test_strip_think_tags_removes_pair_and_keeps_pure_text(self):
        cleaned = strip_think_tags("<think>内部</think>纯客服应答文本")
        self.assertEqual("纯客服应答文本", cleaned)

    def test_empty_input_is_not_blocked(self):
        result = detect_internal_text("")
        self.assertFalse(result.blocked)
        result = detect_internal_text(None)
        self.assertFalse(result.blocked)

    def test_to_audit_dict_contains_original_and_matched(self):
        result = detect_internal_text("<think>x</think>亲，您好。")
        d = result.to_audit_dict()
        self.assertTrue(d["has_think_tag"])
        self.assertEqual("think_tag", d["reason"])
        self.assertIn("<think>x</think>亲，您好。", d["original_text"])
        self.assertNotIn("<think>", d["stripped_text"])


class ReplyGuardIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "guard.db"),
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

        bot = _AsyncBot(result=reply)
        handler = AIReplyHandler(bot=bot)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()
        with patch.object(operations_service, "mark_result") as mark_result, patch.object(
            operations_service, "create_alert"
        ) as create_alert:
            handled = await handler.handle(self.context, self.metadata)
        return handler, bot, mark_result, create_alert, handled

    async def test_think_leak_is_blocked_before_send_and_audited(self):
        leaked = (
            "<think>用户发送了图片但我看不懂。根据要求，无法识别表情/GIF 时要礼貌说明，"
            "这里应该同样处理。</think>亲，这张图片我这边暂时看不清具体意思～"
        )
        handler, bot, mark_result, create_alert, handled = await self._run_handler(leaked)

        self.assertTrue(handled)
        handler._send_reply.assert_not_awaited()
        # 复用 ai_handoff 转人工
        mark_result.assert_called_once()
        kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", kwargs["handler"])
        self.assertEqual("transferred", kwargs["status"])
        self.assertIsNone(kwargs["outbound_content"])
        self.assertIn("internal_text_blocked", kwargs["error_message"])
        # 合规告警
        create_alert.assert_called_once()
        # create_alert 的 alert_type 为位置参数（create_alert(alert_type, title, ...)）
        self.assertEqual("compliance", create_alert.call_args.args[0])
        # audit_logs 记录命中规则与原文
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual("internal_text_blocked", row.action)
        detail = json.loads(row.detail)
        self.assertTrue(detail["has_think_tag"])
        self.assertEqual("think_tag", detail["reason"])
        self.assertEqual(leaked, detail["original_text"])
        self.assertEqual("message-1", row.resource_id)
        self.assertEqual("shop-1", row.shop_raw_id)

    async def test_instruction_phrase_reply_is_blocked_and_audited(self):
        leaked = "请用温和、自然的客服口吻回复：\"亲，您好\""
        handler, bot, mark_result, create_alert, handled = await self._run_handler(leaked)

        self.assertTrue(handled)
        handler._send_reply.assert_not_awaited()
        kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", kwargs["handler"])
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        detail = json.loads(rows[0].detail)
        self.assertIn("original_text", detail)
        self.assertEqual(leaked, detail["original_text"])
        self.assertTrue(detail["matched_phrases"])

    async def test_normal_reply_still_sends_without_audit(self):
        from database.operations_service import operations_service

        reply = "您好，订单会按页面承诺时效发出。"
        bot = _AsyncBot(result=reply)
        handler = __import__("Message.handlers.ai_handler", fromlist=["AIReplyHandler"]).AIReplyHandler(bot=bot)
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
        create_alert.assert_not_called()
        with self.manager.session_scope() as session:
            self.assertEqual(0, session.query(AuditLog).count())


if __name__ == "__main__":
    unittest.main()
