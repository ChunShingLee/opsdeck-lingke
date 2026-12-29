import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from Agent.CustomerAgent.custom.agent_config import AgentConfig
from Agent.CustomerAgent.custom.customer_agent import CustomerAgent
from Agent.CustomerAgent.custom.errors import AIReplyUnavailableError
from Message.handlers.ai_handler import AIReplyHandler
from bridge.context import ChannelType, Context, ContextType, PinduoduoKwargs
from bridge.reply import Reply, ReplyType
from database.operations_service import operations_service


class CustomerAgentSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_initialize_async_raises_controlled_error_for_invalid_config(self):
        agent = CustomerAgent()
        invalid = AgentConfig(backend="builtin", api_key="", model_name="")

        with patch.object(AgentConfig, "load_from_config", return_value=invalid):
            with self.assertRaises(AIReplyUnavailableError) as raised:
                await agent.initialize_async()

        self.assertEqual("configuration_invalid", raised.exception.code)
        self.assertFalse(agent._is_initialized)

    async def test_llm_exception_never_becomes_reply_text(self):
        agent = CustomerAgent()
        agent._llm_client = SimpleNamespace(chat=AsyncMock(side_effect=RuntimeError("upstream failed")))

        with self.assertRaises(AIReplyUnavailableError) as raised:
            await agent._run_agent_loop([], {})

        self.assertEqual("llm_request_failed", raised.exception.code)

    async def test_empty_final_reply_is_rejected_and_not_saved(self):
        agent = CustomerAgent()
        agent._is_initialized = True
        agent._message_builder = Mock()
        agent._message_builder.build_messages.return_value = []
        agent._session_manager = Mock()
        agent._session_manager.get_history.return_value = []
        agent._session_manager.should_compress.return_value = False
        agent._session_manager.add_message.return_value = True
        agent._run_agent_loop = AsyncMock(return_value="   ")

        with self.assertRaises(AIReplyUnavailableError) as raised:
            await agent.async_reply("hello")

        self.assertEqual("empty_reply", raised.exception.code)
        # 买家消息会先落库；空回复不得再写入 assistant
        calls = agent._session_manager.add_message.call_args_list
        self.assertEqual(1, len(calls))
        kwargs = calls[0].kwargs or {}
        if not kwargs and calls[0].args:
            # positional fallback
            kwargs = {"role": calls[0].args[1] if len(calls[0].args) > 1 else None}
        self.assertEqual("user", kwargs.get("role"))
        self.assertEqual("hello", kwargs.get("content") or (calls[0].kwargs or {}).get("content"))
        # ensure assistant not saved on empty reply
        roles = [
            (c.kwargs or {}).get("role")
            or (c.args[1] if len(c.args) > 1 else None)
            for c in calls
        ]
        self.assertEqual(["user"], roles)

    def test_session_id_is_per_buyer_not_shop_account(self):
        ctx = Context(
            type=ContextType.TEXT,
            content="这个多重",
            channel_type=ChannelType.PINDUODUO,
            kwargs=PinduoduoKwargs(
                shop_id="971245842",
                user_id="174213938",
                from_uid="4726806273194",
            ),
        )
        sid = CustomerAgent._build_session_id(ctx, "这个多重")
        self.assertEqual("pinduoduo:971245842:4726806273194", sid)
        self.assertNotIn("174213938", sid)

    def test_extract_current_goods_from_history(self):
        from Agent.CustomerAgent.custom.message_builder import MessageBuilder

        history = [
            {
                "role": "user",
                "content": "商品：百思童年冰雪奇缘迪士尼联名太空沙，商品ID：969468366045",
            },
            {"role": "assistant", "content": "收到，您看的是这款太空沙。"},
        ]
        goods = MessageBuilder._extract_current_goods("这个多重的呀", history, {})
        self.assertEqual("969468366045", goods["goods_id"])
        self.assertIn("太空沙", goods["goods_name"])


class _AsyncBot:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error

    async def async_reply(self, query, context):
        if self.error:
            raise self.error
        return self.result


class AIReplyHandlerSafetyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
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

    async def _assert_blocked(self, bot):
        handler = AIReplyHandler(bot=bot)
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()

        with patch.object(operations_service, "mark_result") as mark_result, patch.object(
            operations_service, "create_alert"
        ) as create_alert:
            handled = await handler.handle(self.context, self.metadata)

        self.assertTrue(handled)
        handler._send_reply.assert_not_awaited()
        mark_result.assert_called_once()
        result_kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai_handoff", result_kwargs["handler"])
        self.assertEqual("transferred", result_kwargs["status"])
        self.assertTrue(result_kwargs["success"])
        self.assertTrue(result_kwargs["transferred"])
        self.assertIsNone(result_kwargs["outbound_content"])
        create_alert.assert_called_once()
        self.assertEqual("shop-1", create_alert.call_args.kwargs["shop_id"])

    async def test_initialization_failure_is_never_sent(self):
        await self._assert_blocked(
            _AsyncBot(error=AIReplyUnavailableError("not ready", code="initialization_failed"))
        )

    async def test_api_exception_is_never_sent(self):
        await self._assert_blocked(_AsyncBot(error=RuntimeError("network down")))

    async def test_empty_reply_is_never_sent(self):
        await self._assert_blocked(_AsyncBot(result=Reply(ReplyType.TEXT, "")))

    async def test_internal_error_messages_are_never_sent(self):
        unsafe_replies = (
            "AI客服初始化失败，请检查配置。",
            "AI 服务暂时不可用：API error",
            "LLM 调用失败，请检查 API Key",
            "Traceback (most recent call last): something",
        )
        for content in unsafe_replies:
            with self.subTest(content=content):
                await self._assert_blocked(_AsyncBot(result=Reply(ReplyType.TEXT, content)))

    async def test_normal_model_reply_is_sent_and_recorded(self):
        reply = "您好，订单会按页面承诺时效发出。"
        handler = AIReplyHandler(bot=_AsyncBot(result=Reply(ReplyType.TEXT, reply)))
        handler._send_reply = AsyncMock(return_value=True)
        handler.log_message = AsyncMock()

        with patch.object(operations_service, "mark_result") as mark_result, patch.object(
            operations_service, "create_alert"
        ) as create_alert:
            handled = await handler.handle(self.context, self.metadata)

        self.assertTrue(handled)
        handler._send_reply.assert_awaited_once_with(self.context, reply, self.metadata)
        mark_result.assert_called_once()
        result_kwargs = mark_result.call_args.kwargs
        self.assertEqual("ai", result_kwargs["handler"])
        self.assertEqual("replied", result_kwargs["status"])
        self.assertTrue(result_kwargs["success"])
        self.assertEqual(reply, result_kwargs["outbound_content"])
        create_alert.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class LLMClientRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_llm_transient_retry_then_success(self):
        from Agent.CustomerAgent.custom.llm_client import LLMClient, LLMResponse

        client = LLMClient(
            api_key="k",
            api_base="https://example.invalid/v1",
            model_name="m",
            temperature=0.2,
            max_attempts=3,
            backoff_base_seconds=0.01,
            backoff_cap_seconds=0.02,
        )

        class _Msg:
            content = "ok"
            tool_calls = None

        class _Choice:
            message = _Msg()

        class _Resp:
            choices = [_Choice()]
            usage = None

        class _Completions:
            def __init__(self):
                self.calls = 0

            async def create(self, **kwargs):
                self.calls += 1
                if self.calls < 3:
                    raise TimeoutError("upstream timeout")
                return _Resp()

        class _Chat:
            def __init__(self, completions):
                self.completions = completions

        completions = _Completions()
        client._client = SimpleNamespace(chat=_Chat(completions))

        with patch("Agent.CustomerAgent.custom.llm_client.ChatCompletionsRequest", return_value=SimpleNamespace(model_dump=lambda exclude_none=True: {})):
            result = await client.chat([{"role": "user", "content": "hi"}])

        self.assertEqual("ok", result.content)
        self.assertEqual(3, completions.calls)

    async def test_llm_non_transient_fails_immediately(self):
        from Agent.CustomerAgent.custom.llm_client import (
            LLMClient,
            LLMProvidersExhaustedError,
        )

        client = LLMClient(
            api_key="k",
            api_base="https://example.invalid/v1",
            model_name="m",
            temperature=0.2,
            max_attempts=3,
            backoff_base_seconds=0.01,
            backoff_cap_seconds=0.02,
        )

        class _Completions:
            def __init__(self):
                self.calls = 0

            async def create(self, **kwargs):
                self.calls += 1
                raise RuntimeError("invalid api key")

        class _Chat:
            def __init__(self, completions):
                self.completions = completions

        completions = _Completions()
        client._client = SimpleNamespace(chat=_Chat(completions))

        with patch("Agent.CustomerAgent.custom.llm_client.ChatCompletionsRequest", return_value=SimpleNamespace(model_dump=lambda exclude_none=True: {})):
            with self.assertRaises(LLMProvidersExhaustedError) as raised:
                await client.chat([{"role": "user", "content": "hi"}])
        self.assertIsInstance(raised.exception.last_error, RuntimeError)
        self.assertEqual(1, completions.calls)


class CustomerAgentHotReloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_runtime_hot_reload_rebuilds_message_builder(self):
        agent = CustomerAgent()
        agent._is_initialized = True
        agent._runtime_refresh_interval_seconds = 0
        agent._runtime_cache_loaded_at = 0
        agent._runtime_cache_fingerprint = "old"
        agent._config = AgentConfig(
            backend="builtin",
            api_key="k",
            model_name="m",
            role_prompt="base",
            tone="",
            response_style="",
            language_policy="",
            few_shot_examples=[],
            instructions=[],
            forbidden_topics=[],
            handoff_rules=[],
        )
        agent._message_builder = Mock()

        runtime = {
            "prompt": {
                "id": 9,
                "version": 3,
                "role_prompt": "hot-role",
                "tone": "温柔",
                "response_style": "",
                "language_policy": "",
                "few_shot_examples": [],
                "instructions": ["按店铺 SOP"],
                "forbidden_topics": [],
                "handoff_rules": [],
            },
            "skills": [
                {
                    "id": 1,
                    "name": "发货时效",
                    "content": "先查物流再回复",
                    "enabled": True,
                    "priority": 10,
                    "version": 2,
                    "updated_at": "2026-07-15T00:00:00",
                }
            ],
        }

        with patch("database.agent_governance_service.AgentGovernanceService") as gov_cls:
            gov_cls.return_value.runtime_context.return_value = runtime
            await agent._maybe_refresh_runtime_context()

        self.assertIsNotNone(agent._message_builder)
        self.assertIn("hot-role", agent._message_builder.system_prompt)
        self.assertIn("发货时效", agent._message_builder.system_prompt)
        self.assertNotEqual("old", agent._runtime_cache_fingerprint)

    async def test_active_profile_overrides_config_defaults(self):
        from Agent.CustomerAgent.custom.customer_agent import CustomerAgent
        from Agent.CustomerAgent.custom.agent_config import AgentConfig

        agent = CustomerAgent()
        agent._is_initialized = True
        agent._runtime_refresh_interval_seconds = 0
        agent._runtime_cache_loaded_at = 0
        agent._runtime_cache_fingerprint = "old"
        agent._config = AgentConfig(
            backend="builtin", api_key="k", model_name="m",
            role_prompt="config-role", tone="config-tone", response_style="config-style",
        )
        agent._message_builder = Mock()
        runtime = {
            "prompt": {
                "id": 9, "version": 3, "role_prompt": "profile-role",
                "tone": "profile-tone", "response_style": "profile-style",
                "language_policy": "简体中文", "few_shot_examples": [],
                "instructions": [], "forbidden_topics": [], "handoff_rules": [],
            },
            "skills": [],
        }
        with patch("database.agent_governance_service.AgentGovernanceService") as gov_cls:
            gov_cls.return_value.runtime_context.return_value = runtime
            await agent._maybe_refresh_runtime_context()
        self.assertIn("profile-role", agent._message_builder.system_prompt)
        self.assertNotIn("config-role", agent._message_builder.system_prompt)

    async def test_runtime_hot_reload_failure_keeps_previous_builder(self):
        agent = CustomerAgent()
        agent._is_initialized = True
        agent._runtime_refresh_interval_seconds = 0
        agent._runtime_cache_loaded_at = 0
        agent._runtime_cache_fingerprint = "keep"
        previous = Mock(name="previous_builder")
        agent._message_builder = previous
        agent._config = AgentConfig(backend="builtin", api_key="k", model_name="m")

        with patch("database.agent_governance_service.AgentGovernanceService") as gov_cls:
            gov_cls.return_value.runtime_context.side_effect = RuntimeError("db down")
            await agent._maybe_refresh_runtime_context()

        self.assertIs(previous, agent._message_builder)
        self.assertEqual("keep", agent._runtime_cache_fingerprint)


class RecentMessagesErrorFieldTests(unittest.TestCase):
    def test_recent_messages_includes_error_message_field(self):
        # Structural guarantee for conversation UX; does not require DB rows.
        import inspect
        from database.operations_service import OperationsService

        source = inspect.getsource(OperationsService.recent_messages)
        self.assertIn("error_message", source)

