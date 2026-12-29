"""图片/视频消息视觉路由测试。

覆盖：
1. 分流结果（VisionResult）：
   - 有咨询意图（商品实拍/破损/聊天截图/快递单）→ 识别描述拼进主模型 query；
   - 纯表情/GIF → 维持礼貌澄清话术路径（不拼识别描述）；
   - 识别失败（链接失效/超时/格式不支持/未配置）→ 引导买家文字描述，
     绝不返回"看不清图片"模板话术，也不暴露模型/系统信息。
2. 处置层：识别失败写 audit_logs（vision_failed）供排查；成功写 vision_success。
3. 分布统计 media_routing_stats：成功/失败/未处理占比。
4. ai_handler 集成：IMAGE 消息先走视觉分流，识别结果拼接进上下文后交主模型；
   失败时主模型收到"引导文字描述"指令，仍正常生成并发送纯客服话术。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.di_container import container
from Message.handlers.vision_handler import (
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    VISION_ACTION_FAILED,
    VISION_ACTION_SUCCESS,
    VisionDownloadError,
    VisionHandler,
    VisionResult,
    media_routing_stats,
)
from database.db_manager import DatabaseManager
from database.models import AuditLog, MessageRecord


class MemoryCredentialStore:
    def new_reference(self): return "vision-ref"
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


def _image_context(msg_id="msg-img-1", shop_id="shop-1", buyer="buyer-1", url="https://example.com/a.jpeg"):
    from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
    return Context(
        type=ContextType.IMAGE,
        content=url,
        channel_type=ChannelType.PINDUODUO,
        kwargs=PinduoduoKwargs(
            msg_id=msg_id,
            shop_id=shop_id,
            user_id="account-1",
            from_uid=buyer,
            raw_data={
                "message": {
                    "info": {"image_url": url},
                }
            },
        ),
    )


class VisionResultQueryTests(unittest.TestCase):
    """纯函数：分流结果 → 主模型 query。"""

    def test_consult_intent_splices_description_into_query(self):
        result = VisionResult(
            status="success",
            is_pure_emotion=False,
            description="图片是磁力积木包装盒，可见商品名'纽奇磁力片'，外盒有轻微破损。",
            image_url="https://x/a.jpeg",
        )
        q = result.to_query()
        self.assertIn("视觉识别结果", q)
        self.assertIn("磁力积木包装盒", q)
        self.assertIn("破损", q)

    def test_pure_emotion_keeps_clarification_path(self):
        result = VisionResult(
            status="success", is_pure_emotion=True, description="", image_url="https://x/e.gif"
        )
        q = result.to_query()
        self.assertIn("纯表情/贴图图片", q)
        self.assertIn("无商品、文字、破损、单据等咨询意图", q)
        self.assertNotIn("视觉识别结果", q)

    def test_failed_guides_text_description_not_template(self):
        for reason in ("download_failed", "timeout", "not_image_content_type", "vision_not_configured", "no_media_url"):
            result = VisionResult(status="failed", reason=reason, image_url="https://x/a.jpeg")
            q = result.to_query()
            self.assertIn("无法识别", q, reason)
            self.assertIn("改用文字描述", q, reason)
            # 引导文本不内嵌"看不清图片/视频"字面模板话术（避免被模型回显）
            for banned in ("看不清图片", "看不太清", "无法查看", "不要使用"):
                self.assertNotIn(banned, q, f"{reason}: {q}")
            # 不虚构图片内容（无"识别到/视觉识别结果"）
            self.assertNotIn("视觉识别结果", q, reason)
            self.assertNotIn("识别到", q, reason)
            # 不暴露模型/系统信息
            self.assertNotIn("LLM", q)
            self.assertNotIn("OpenAI", q)
            self.assertNotIn("API", q)
            # 内部失败原因只用于审计，不进主模型 query
            self.assertNotIn(reason, q, reason)
            self.assertNotIn("链接失效", q, reason)


class VisionExtractTests(unittest.TestCase):
    def setUp(self):
        self.handler = VisionHandler()

    def test_extract_from_raw_data_image_url(self):
        url, media_type = self.handler.extract_media_url(_image_context())
        self.assertEqual("https://example.com/a.jpeg", url)
        self.assertEqual(MEDIA_TYPE_IMAGE, media_type)

    def test_extract_from_content_when_raw_missing(self):
        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        ctx = Context(
            type=ContextType.IMAGE,
            content="https://example.com/b.jpeg",
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(msg_id="m", shop_id="s"),
        )
        url, media_type = self.handler.extract_media_url(ctx)
        self.assertEqual("https://example.com/b.jpeg", url)

    def test_extract_no_url(self):
        from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
        ctx = Context(
            type=ContextType.IMAGE,
            content="本地文件不在此列",
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(msg_id="m", shop_id="s"),
        )
        url, media_type = self.handler.extract_media_url(ctx)
        self.assertIsNone(url)


class VisionAnalyzeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.handler = VisionHandler()

    async def _analyze(self, raw_payload, *, download=None, url="https://example.com/a.jpeg"):
        with patch.object(self.handler, "enabled", return_value=True), \
             patch.object(self.handler, "_call_vision", return_value=raw_payload):
            if download is not None:
                with patch.object(self.handler, "_download", new=AsyncMock(side_effect=download)):
                    return await self.handler.analyze(_image_context(url=url))
            with patch.object(self.handler, "_download", new=AsyncMock(return_value=(b"\xff\xd8fake", "image/jpeg"))):
                return await self.handler.analyze(_image_context(url=url))

    async def test_consult_intent_success(self):
        result = await self._analyze(
            '{"is_pure_emotion": false, "description": "快递单，运单号 884 开头，外箱有压痕。"}'
        )
        self.assertEqual("success", result.status)
        self.assertFalse(result.is_pure_emotion)
        self.assertIn("快递单", result.description)
        self.assertEqual("https://example.com/a.jpeg", result.image_url)

    async def test_pure_emotion_success(self):
        result = await self._analyze('{"is_pure_emotion": true, "description": ""}')
        self.assertEqual("success", result.status)
        self.assertTrue(result.is_pure_emotion)
        self.assertEqual("", result.description)

    async def test_download_failure_returns_failed(self):
        result = await self._analyze(
            "unused",
            download=VisionDownloadError("download_failed: httpx.ConnectError: dead link"),
        )
        self.assertTrue(result.failed)
        self.assertEqual("vision_error", result.reason)

    async def test_not_image_content_type_returns_failed(self):
        result = await self._analyze(
            "unused",
            download=VisionDownloadError("not_image_content_type: text/html"),
        )
        self.assertTrue(result.failed)
        self.assertEqual("vision_error", result.reason)

    async def test_no_media_url_returns_failed(self):
        with patch.object(self.handler, "enabled", return_value=True):
            from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
            ctx = Context(
                type=ContextType.IMAGE,
                content="无链接",
                channel_type=ChannelType.PINDUODUO,
                kwargs=PinduoduoKwargs(msg_id="m", shop_id="s"),
            )
            result = await self.handler.analyze(ctx)
        self.assertTrue(result.failed)
        self.assertEqual("no_media_url", result.reason)

    async def test_vision_disabled_returns_failed(self):
        with patch.object(self.handler, "enabled", return_value=False):
            result = await self.handler.analyze(_image_context())
        self.assertTrue(result.failed)
        self.assertEqual("vision_disabled", result.reason)

    async def test_timeout_returns_failed(self):
        async def slow(*args, **kwargs):
            await asyncio.sleep(10)
            return b"x", "image/jpeg"
        import asyncio
        with patch.object(self.handler, "enabled", return_value=True), \
             patch.object(self.handler, "timeout_seconds", return_value=0.05), \
             patch.object(self.handler, "_download", new=AsyncMock(side_effect=slow)):
            result = await self.handler.analyze(_image_context())
        self.assertTrue(result.failed)
        self.assertEqual("timeout", result.reason)


class VisionAuditAndStatsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "vision.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        container.register_singleton(DatabaseManager, instance=self.manager)
        container._singletons.pop("DatabaseManager", None)
        self.handler = VisionHandler()

    def tearDown(self):
        self.temp.cleanup()

    def _seed_messages(self):
        with self.manager.session_scope() as session:
            rows = [
                MessageRecord(
                    shop_raw_id="shop-1", message_type="image", handler="ai",
                    status="replied", source_message_id="m-img-1",
                    outbound_content="亲，这张图片……（旧模板话术）",
                ),
                MessageRecord(
                    shop_raw_id="shop-1", message_type="image", handler="ai",
                    status="replied", source_message_id="m-img-2",
                    outbound_content="亲，识别到商品破损……",
                ),
                MessageRecord(
                    shop_raw_id="shop-1", message_type="video", handler="ai",
                    status="replied", source_message_id="m-vid-1",
                    outbound_content="亲，请用文字描述问题……",
                ),
            ]
            session.add_all(rows)

    def test_record_failure_writes_audit(self):
        ctx = _image_context(msg_id="m-fail-1")
        result = VisionResult(status="failed", reason="timeout", image_url="https://x/a.jpeg")
        self.handler.record_result(ctx, result)
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual(VISION_ACTION_FAILED, row.action)
        self.assertEqual("m-fail-1", row.resource_id)
        self.assertEqual("shop-1", row.shop_raw_id)
        detail = json.loads(row.detail)
        self.assertEqual("failed", detail["status"])
        self.assertEqual("timeout", detail["reason"])

    def test_record_success_writes_audit(self):
        ctx = _image_context(msg_id="m-ok-1")
        result = VisionResult(status="success", is_pure_emotion=False, description="商品实拍图")
        self.handler.record_result(ctx, result)
        with self.manager.session_scope() as session:
            rows = session.query(AuditLog).all()
        self.assertEqual(1, len(rows))
        self.assertEqual(VISION_ACTION_SUCCESS, rows[0].action)

    def test_media_routing_stats_distribution(self):
        self._seed_messages()
        with self.manager.session_scope() as session:
            session.add(AuditLog(
                username="system", action=VISION_ACTION_SUCCESS,
                resource_type="media_message", resource_id="m-img-2",
                shop_raw_id="shop-1",
                detail=json.dumps({"status": "success"}),
            ))
            session.add(AuditLog(
                username="system", action=VISION_ACTION_FAILED,
                resource_type="media_message", resource_id="m-vid-1",
                shop_raw_id="shop-1",
                detail=json.dumps({"status": "failed", "reason": "timeout"}),
            ))
        with self.manager.session_scope() as session:
            stats = media_routing_stats(session)
        self.assertEqual(3, stats["total"])
        self.assertEqual(1, stats["success"])
        self.assertEqual(1, stats["failed"])
        self.assertEqual(1, stats["unrouted"])
        self.assertAlmostEqual(round(100.0 / 3, 2), stats["success_rate"])
        self.assertAlmostEqual(round(100.0 / 3, 2), stats["failed_rate"])
        self.assertAlmostEqual(round(100.0 / 3, 2), stats["unrouted_rate"])


class VisionAiHandlerIntegrationTests(unittest.IsolatedAsyncioTestCase):
    """ai_handler 集成：图片分流 → 识别结果拼接 → 主模型生成 → 守卫放行后发送。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = DatabaseManager(
            str(Path(self.temp.name) / "guard.db"),
            credential_store=MemoryCredentialStore(),
            migrate_legacy_credentials=False,
        )
        container.register_singleton(DatabaseManager, instance=self.manager)
        container._singletons.pop("DatabaseManager", None)
        from database.operations_service import operations_service
        self.operations_service = operations_service

    def tearDown(self):
        self.temp.cleanup()

    async def _run_image(self, vision_result, bot_reply="亲，已为您识别：包装盒有轻微破损，建议售后处理～"):
        from Message.handlers.ai_handler import AIReplyHandler
        from Message.handlers.vision_handler import vision_handler

        bot = _AsyncBot(result=bot_reply)
        handler = AIReplyHandler(bot=bot)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()
        ctx = _image_context(msg_id="m-integ-1")

        with patch.object(vision_handler, "enabled", return_value=True), \
             patch.object(vision_handler, "analyze", new=AsyncMock(return_value=vision_result)), \
             patch.object(vision_handler, "record_result", return_value=None):
            handled = await handler.handle(ctx, {
                "shop_id": "shop-1",
                "user_id": "account-1",
                "from_uid": "buyer-1",
            })
        return handler, bot, handled

    async def test_consult_image_splices_vision_into_main_model_query(self):
        result = VisionResult(
            status="success", is_pure_emotion=False,
            description="包装盒有轻微破损", image_url="https://x/a.jpeg",
        )
        handler, bot, handled = await self._run_image(result)
        self.assertTrue(handled)
        # 识别结果已拼接进主模型 query
        self.assertIn("视觉识别结果", bot.last_query)
        self.assertIn("包装盒有轻微破损", bot.last_query)
        # 主模型回复正常发送
        handler._send_reply.assert_awaited_once()
        self.assertEqual("亲，已为您识别：包装盒有轻微破损，建议售后处理～",
                         handler._send_reply.call_args.args[1])

    async def test_pure_emotion_keeps_clarification_path(self):
        result = VisionResult(status="success", is_pure_emotion=True, description="", image_url="https://x/e.gif")
        handler, bot, handled = await self._run_image(result, bot_reply="亲，这个表情我这边暂时看不清具体意思～您想咨询商品、发货还是售后呢？")
        self.assertTrue(handled)
        self.assertIn("纯表情/贴图图片", bot.last_query)
        handler._send_reply.assert_awaited_once()
        self.assertIn("看不清具体意思", handler._send_reply.call_args.args[1])

    async def test_vision_failure_guides_text_and_still_sends_pure_reply(self):
        result = VisionResult(status="failed", reason="timeout", image_url="https://x/a.jpeg")
        handler, bot, handled = await self._run_image(
            result,
            bot_reply="亲，这张图片暂时没法直接看清呢～麻烦您用文字描述一下想咨询的问题（商品、发货还是售后），我马上帮您处理～",
        )
        self.assertTrue(handled)
        # 主模型收到的 query 是"引导文字描述"，不是"看不清图片"模板
        self.assertIn("改用文字描述", bot.last_query)
        self.assertNotIn("看不清图片", bot.last_query)
        handler._send_reply.assert_awaited_once()
        self.assertIn("用文字描述", handler._send_reply.call_args.args[1])

    async def test_think_leak_in_vision_context_reply_is_still_blocked(self):
        """视觉路径下生成回复仍必须过回复守卫：think 泄漏照常拦截。"""
        from Message.handlers.ai_handler import AIReplyHandler
        from Message.handlers.vision_handler import vision_handler
        from database.operations_service import operations_service

        leaked = (
            "<think>用户发送了图片。根据要求，无法识别时需要礼貌说明。</think>"
            "亲，这张图片我这边暂时看不清具体意思～"
        )
        bot = _AsyncBot(result=leaked)
        handler = AIReplyHandler(bot=bot)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()
        ctx = _image_context(msg_id="m-integ-2")
        with patch.object(vision_handler, "enabled", return_value=True), \
             patch.object(vision_handler, "analyze", new=AsyncMock(
                 return_value=VisionResult(status="failed", reason="timeout"))), \
             patch.object(vision_handler, "record_result", return_value=None), \
             patch.object(operations_service, "mark_result") as mark_result, \
             patch.object(operations_service, "create_alert") as create_alert:
            handled = await handler.handle(ctx, {
                "shop_id": "shop-1", "user_id": "account-1", "from_uid": "buyer-1",
            })
        self.assertTrue(handled)
        handler._send_reply.assert_not_awaited()
        kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", kwargs["handler"])
        self.assertIn("internal_text_blocked", kwargs["error_message"])
        create_alert.assert_called_once()
        self.assertEqual("compliance", create_alert.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
