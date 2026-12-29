import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from Agent.CustomerAgent.custom.message_builder import MessageBuilder
from Agent.CustomerAgent.custom.reply_sanitizer import sanitize_customer_reply
from Agent.CustomerAgent.tools.get_delivery_time import (
    GetDeliveryTimeParams,
    get_delivery_time,
)
from Channel.pinduoduo.pdd_message import MessageTypeHandler
from Message.core.consumer import MessageConsumer
from Message.models.queue_models import MessageWrapper
from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs


class CustomerVoiceRulesTests(unittest.TestCase):
    def test_system_prompt_requires_warm_customer_facing_product_acknowledgement(self):
        builder = MessageBuilder(
            role_prompt="你是美好童年趣玩社在线客服。",
            tone="有温度、像熟悉商品的专业店员。",
            response_style="商品卡只自然接话，禁止说已切换、已锁定等内部状态。",
            instructions=[
                "商品卡确认要面向客户，不暴露系统动作。",
                "没有明确承重参数时，不说页面未标注或我不知道。",
            ],
        )
        prompt = builder.system_prompt
        self.assertIn("有温度", prompt)
        self.assertIn("已切换", prompt)
        self.assertIn("页面未标注", prompt)

    def test_age_is_grounded_in_product_context_not_forced_to_clarify(self):
        builder = MessageBuilder(
            role_prompt="你是美好童年趣玩社在线客服。",
            response_style="根据当前商品信息回答。",
        )
        self.assertNotIn("亲，是给3岁宝宝还是30岁成人用呢？", builder.system_prompt)

    def test_customer_reply_strips_markdown_but_preserves_plain_text(self):
        self.assertEqual(
            "亲，这款可以用。注意放平使用。",
            sanitize_customer_reply("**亲**，这款可以用。\n\n- 注意放平使用。"),
        )

    def test_delivery_tool_uses_live_detail_when_knowledge_has_no_shipping_time(self):
        with patch(
            "Agent.CustomerAgent.tools.get_delivery_time.KnowledgeService"
        ) as knowledge_cls, patch(
            "Agent.CustomerAgent.tools.get_delivery_time.ProductManager"
        ) as product_cls:
            knowledge_cls.return_value.get_runtime_product_by_goods_id.return_value = type(
                "Row", (), {"goods_name": "测试商品", "extracted_content": "适合3岁以上"}
            )()
            product_cls.return_value.get_product_detail.return_value = {
                "success": True,
                "product_info": {
                    "goods_name": "测试商品",
                    "detail_text": "承诺48小时内发货，偏远地区以物流为准",
                },
            }
            result = get_delivery_time(GetDeliveryTimeParams(goods_id=10001, shop_id=971245842, user_id="174213938"))
        self.assertIn("48小时内发货", result)
        product_cls.return_value.get_product_detail.assert_called_once_with(10001)

    def test_delivery_tool_does_not_invent_time_when_no_source_has_one(self):
        with patch(
            "Agent.CustomerAgent.tools.get_delivery_time.KnowledgeService"
        ) as knowledge_cls, patch(
            "Agent.CustomerAgent.tools.get_delivery_time.ProductManager"
        ) as product_cls:
            knowledge_cls.return_value.get_runtime_product_by_goods_id.return_value = None
            product_cls.return_value.get_product_detail.return_value = {
                "success": True,
                "product_info": {"goods_name": "测试商品", "detail_text": "儿童益智玩具"},
            }
            result = get_delivery_time(GetDeliveryTimeParams(goods_id=10001, shop_id=971245842, user_id="174213938"))
        self.assertIn("未找到明确发货时效", result)
        self.assertNotIn("48小时", result)

    def test_delivery_rule_allows_handoff_when_information_is_truly_unavailable(self):
        builder = MessageBuilder(role_prompt="你是美好童年趣玩社在线客服。")
        self.assertIn("必要时可转人工", builder.system_prompt)
        self.assertNotIn("也不要直接转人工", builder.system_prompt)

    def test_emotion_without_description_becomes_a_customer_facing_clarification(self):
        message_type, content = MessageTypeHandler.handle_emotion(
            {"message": {"info": {"description": ""}}}
        )
        self.assertEqual(ContextType.EMOTION, message_type)
        self.assertIn("看不清", content)
        self.assertIn("想咨询", content)

    def test_recognized_emotion_keeps_its_meaning_for_the_agent(self):
        message_type, content = MessageTypeHandler.handle_emotion(
            {"message": {"info": {"description": "发什么快递"}}}
        )
        self.assertEqual(ContextType.EMOTION, message_type)
        self.assertIn("发什么快递", content)


class BuyerSerialConsumerTests(unittest.IsolatedAsyncioTestCase):
    def _wrapper(self, buyer_uid: str, text: str) -> MessageWrapper:
        context = Context(
            type=ContextType.TEXT,
            content=text,
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(
                msg_id=f"msg-{buyer_uid}-{text}",
                shop_id="971245842",
                user_id="174213938",
                from_uid=buyer_uid,
            ),
        )
        return MessageWrapper(message_id="", context=context, timestamp=0)

    async def test_same_buyer_is_processed_in_arrival_order(self):
        consumer = MessageConsumer("test-buyer-serial", max_concurrent=10)
        started_second = asyncio.Event()
        first_complete = asyncio.Event()
        events = []

        class Handler:
            def can_handle(self, _context):
                return True

            async def handle(self, context, _metadata):
                events.append(f"start:{context.content}")
                if context.content == "first":
                    await asyncio.sleep(0.03)
                    first_complete.set()
                else:
                    started_second.set()
                events.append(f"end:{context.content}")
                return True

        consumer.add_handler(Handler())
        task_one = asyncio.create_task(consumer._process_message(self._wrapper("buyer-1", "first")))
        await asyncio.sleep(0.005)
        task_two = asyncio.create_task(consumer._process_message(self._wrapper("buyer-1", "second")))
        await asyncio.sleep(0.01)
        self.assertFalse(started_second.is_set())
        await asyncio.gather(task_one, task_two)
        self.assertTrue(first_complete.is_set())
        self.assertEqual(
            ["start:first", "end:first", "start:second", "end:second"],
            events,
        )

    async def test_different_buyers_can_still_run_in_parallel(self):
        consumer = MessageConsumer("test-buyer-parallel", max_concurrent=10)
        both_started = asyncio.Event()
        release = asyncio.Event()
        started = set()

        class Handler:
            def can_handle(self, _context):
                return True

            async def handle(self, context, _metadata):
                started.add(context.kwargs.from_uid)
                if len(started) == 2:
                    both_started.set()
                await release.wait()
                return True

        consumer.add_handler(Handler())
        one = asyncio.create_task(consumer._process_message(self._wrapper("buyer-1", "one")))
        two = asyncio.create_task(consumer._process_message(self._wrapper("buyer-2", "two")))
        await asyncio.wait_for(both_started.wait(), timeout=0.2)
        release.set()
        await asyncio.gather(one, two)


if __name__ == "__main__":
    unittest.main()
