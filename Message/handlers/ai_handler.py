"""AI 回复处理器。

安全原则：只有明确、非空且不包含内部错误信息的模型结果才能进入发送接口。
模型未配置、初始化失败、API 异常、空回复和发送失败都只记录为人工待处理，
默认不发送任何兜底话术。
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Dict

from Agent.bot import Bot
from Agent.CustomerAgent.custom.errors import AIReplyUnavailableError
from Agent.CustomerAgent.custom.reply_sanitizer import sanitize_customer_reply
from bridge.context import Context, ContextType
from .base import BaseHandler
from .preprocessor import MessagePreprocessor
from core.sensitive_word.service import ACTION_BLOCKED, sensitive_word_service
from core.reply_guard_service import reply_guard_service
from .vision_handler import vision_handler


_SEND_DEADLINE_GUARD_SECONDS = 0.5


_INTERNAL_ERROR_PATTERNS = (
    re.compile(r"AI客服初始化失败", re.IGNORECASE),
    re.compile(r"AI\s*服务暂时不可用", re.IGNORECASE),
    re.compile(r"LLM\s*(调用|服务|初始化).*(失败|错误|异常)", re.IGNORECASE),
    re.compile(r"API\s*(调用|请求)?\s*(失败|错误|异常|error)", re.IGNORECASE),
    re.compile(r"Traceback\s*\(most recent call last\)", re.IGNORECASE),
    re.compile(r"请检查.*(配置|API\s*Key|密钥)", re.IGNORECASE),
)


class AIReplyHandler(BaseHandler):
    """生成并发送 AI 回复；失败时阻断发送并交由人工处理。"""

    def __init__(self, bot: Bot = None, auto_reply_types: set = None):
        super().__init__("AIReplyHandler")
        if bot is None:
            try:
                from core.di_container import container
                from Agent.CustomerAgent.custom.customer_agent import CustomerAgent

                bot = container.get(CustomerAgent)
            except Exception as exc:
                from utils.logger_loguru import get_logger

                get_logger("AIReplyHandler").warning(
                    f"从 DI 容器获取 CustomerAgent 失败，将阻断自动回复: {exc}"
                )
        self.bot = bot
        self.preprocessor = MessagePreprocessor()
        self.auto_reply_types = auto_reply_types or {
            ContextType.TEXT,
            ContextType.GOODS_INQUIRY,
            ContextType.GOODS_SPEC,
            ContextType.ORDER_INFO,
            ContextType.IMAGE,
            ContextType.VIDEO,
            ContextType.EMOTION,
        }

    def can_handle(self, context: Context) -> bool:
        return context.type in self.auto_reply_types

    async def handle(self, context: Context, metadata: Dict[str, Any]) -> bool:
        """在消息入队起算的硬预算内生成并发送 AI 回复。"""
        try:
            remaining = self._remaining_budget_seconds(metadata)
            if remaining <= 0:
                raise AIReplyUnavailableError(
                    "消息在队列中已耗尽 3 分钟回复预算，已转人工处理。",
                    code="reply_budget_exhausted",
                )

            # 图片/视频消息：先走视觉模型分流（纯表情维持澄清话术；有咨询意图拼识别结果；
            # 识别失败引导买家文字描述并记录失败）。非媒体消息走原预处理。
            if context.type in (ContextType.IMAGE, ContextType.VIDEO) and vision_handler.enabled():
                vision_result = await vision_handler.analyze(
                    context, remaining_budget=remaining
                )
                await asyncio.to_thread(vision_handler.record_result, context, vision_result)
                processed_content = vision_result.to_query()
            else:
                processed_content = self.preprocessor.process(
                    context.content, context.type
                )
            try:
                reply = sanitize_customer_reply(
                    await asyncio.wait_for(
                        self._get_ai_reply(processed_content, context),
                        timeout=remaining,
                    )
                )
            except asyncio.TimeoutError as exc:
                raise AIReplyUnavailableError(
                    "AI 回复超过剩余平台预算，已转人工处理。",
                    code="reply_timeout",
                ) from exc

            # 回复守卫：剥离 <think> 并对残留指令性措辞兜底检测；命中即拦截不发送。
            guard_result = reply_guard_service.detect(reply)
            if guard_result.blocked:
                await asyncio.to_thread(
                    reply_guard_service.record_blocked, context, guard_result
                )
                self.logger.warning(
                    f"AI 回复含内部思考/指令文本（{guard_result.reason}，"
                    f"命中 {guard_result.matched_phrases or 'think标签'}），已阻断发送并转人工"
                )
                raise AIReplyUnavailableError(
                    "AI 回复包含内部思考或指令文本，已阻断发送并转人工处理。",
                    code="internal_text_blocked",
                )

            if not self._is_safe_reply(reply):
                raise AIReplyUnavailableError(
                    "模型返回了空内容或内部错误信息，已阻止发送。",
                    code="unsafe_reply",
                )

            # 敏感词/违规拦截：发送前检测，命中即阻断并转人工（复用 ai_handoff）。
            sensitive_hits = await asyncio.to_thread(
                sensitive_word_service.check_outbound, reply
            )
            if sensitive_hits:
                await asyncio.to_thread(
                    sensitive_word_service.record_hits,
                    context,
                    reply,
                    sensitive_hits,
                    direction="outbound",
                    action=ACTION_BLOCKED,
                )
                self.logger.warning(
                    f"AI 回复命中敏感词/违规拦截规则（{len(sensitive_hits)} 条），已阻断发送并转人工"
                )
                raise AIReplyUnavailableError(
                    "AI 回复命中敏感词/违规拦截规则，已阻断发送并转人工处理。",
                    code="sensitive_word_blocked",
                )
            if self._remaining_budget_seconds(metadata) <= 0:
                raise AIReplyUnavailableError(
                    "AI 回复生成后已无发送预算，已转人工处理。",
                    code="reply_budget_exhausted",
                )

            if not await self._send_reply(context, reply, metadata):
                await self._mark_manual_required(
                    context,
                    code="send_failed",
                    operator_message="AI 回复已生成，但拼多多发送接口失败或超时。",
                    alert_type="reply",
                    alert_title="自动回复发送失败",
                )
                return True

            try:
                from database.operations_service import operations_service

                await asyncio.to_thread(
                    operations_service.mark_result,
                    context,
                    handler="ai",
                    status="replied",
                    success=True,
                    outbound_content=reply,
                )
            except Exception as exc:
                self.logger.warning(f"记录 AI 回复结果失败: {exc}")
            await self.log_message(context, "AI回复发送成功")
            return True

        except AIReplyUnavailableError as exc:
            self.logger.warning(f"AI 回复已阻断 [{exc.code}]: {exc.operator_message}")
            if exc.code == "sensitive_word_blocked":
                await self._mark_manual_required(
                    context,
                    code=exc.code,
                    operator_message=exc.operator_message,
                    alert_type="compliance",
                    alert_title="敏感词拦截",
                )
            elif exc.code == "internal_text_blocked":
                await self._mark_manual_required(
                    context,
                    code=exc.code,
                    operator_message=exc.operator_message,
                    alert_type="compliance",
                    alert_title="内部指令泄漏拦截",
                )
            else:
                await self._mark_manual_required(
                    context,
                    code=exc.code,
                    operator_message=exc.operator_message,
                    alert_type="llm",
                    alert_title="AI 自动回复不可用",
                )
            return True
        except Exception as exc:
            self.logger.exception(f"AI 回复处理异常，已阻止发送: {exc}")
            await self._mark_manual_required(
                context,
                code="handler_failed",
                operator_message="AI 回复处理异常，请检查服务日志。",
                alert_type="llm",
                alert_title="AI 自动回复处理异常",
            )
            return True

    def _hard_budget_seconds(self) -> float:
        config_obj = getattr(self.bot, "_config", None)
        configured = getattr(config_obj, "hard_reply_timeout_seconds", None)
        if configured is None:
            try:
                from config import get_config

                configured = get_config("agent.reply_timeout_seconds", 60)
            except Exception:
                configured = 60
        return min(180.0, max(5.0, float(configured or 60)))

    def _send_timeout_seconds(self) -> float:
        config_obj = getattr(self.bot, "_config", None)
        configured = getattr(config_obj, "send_timeout_seconds", None)
        if configured is None:
            try:
                from config import get_config

                configured = get_config("agent.send_timeout_seconds", 8.0)
            except Exception:
                configured = 8.0
        return min(30.0, max(1.0, float(configured or 8.0)))

    def _remaining_budget_seconds(self, metadata: Dict[str, Any]) -> float:
        try:
            queued_at = float(metadata.get("timestamp"))
        except (TypeError, ValueError):
            queued_at = time.time()
        elapsed = max(0.0, time.time() - queued_at)
        return max(0.0, self._hard_budget_seconds() - elapsed)

    async def _get_ai_reply(self, query: str, context: Context) -> str:
        if not self.bot:
            raise AIReplyUnavailableError(
                "CustomerAgent 未加载，无法生成自动回复。",
                code="bot_unavailable",
            )

        try:
            if hasattr(self.bot, "async_reply"):
                result = await self.bot.async_reply(query, context)
            elif hasattr(self.bot, "reply"):
                result = await asyncio.to_thread(self.bot.reply, query, context)
            else:
                raise AIReplyUnavailableError(
                    "CustomerAgent 不支持回复接口。",
                    code="bot_interface_missing",
                )
        except AIReplyUnavailableError:
            raise
        except Exception as exc:
            self.logger.exception(f"AI Bot 调用失败: {exc}")
            raise AIReplyUnavailableError(
                "模型服务调用失败，请检查模型配置和服务状态。",
                code="bot_call_failed",
            ) from exc

        content = getattr(result, "content", None)
        if not isinstance(content, str):
            raise AIReplyUnavailableError(
                "模型没有返回文本回复。",
                code="invalid_reply_type",
            )
        return content.strip()

    @staticmethod
    def _is_safe_reply(reply: str) -> bool:
        if not isinstance(reply, str) or not reply.strip():
            return False
        text = reply.strip()
        return not any(pattern.search(text) for pattern in _INTERNAL_ERROR_PATTERNS)

    async def _send_reply(
        self, context: Context, reply: str, metadata: Dict[str, Any]
    ) -> bool:
        try:
            shop_id = metadata.get("shop_id")
            user_id = metadata.get("user_id")
            from_uid = metadata.get("from_uid")
            if not all([shop_id, user_id, from_uid]):
                self.logger.warning("缺少发送上下文，已阻止自动回复")
                return False

            remaining = self._remaining_budget_seconds(metadata)
            if remaining <= _SEND_DEADLINE_GUARD_SECONDS:
                self.logger.warning("发送前剩余平台预算不足，已跳过自动回复")
                return False
            request_timeout = min(
                self._send_timeout_seconds(),
                remaining - _SEND_DEADLINE_GUARD_SECONDS,
            )
            wait_timeout = min(
                remaining,
                request_timeout + _SEND_DEADLINE_GUARD_SECONDS,
            )

            from Channel.pinduoduo.utils.API.send_message import SendMessage

            def send_text():
                return SendMessage(
                    shop_id,
                    user_id,
                    max_retries=0,
                    allow_relogin=False,
                ).send_text(from_uid, reply, timeout=request_timeout)

            result = await asyncio.wait_for(
                asyncio.to_thread(send_text),
                timeout=wait_timeout,
            )
            return isinstance(result, dict) and bool(result.get("success"))
        except asyncio.TimeoutError:
            self.logger.warning("发送 AI 回复超过剩余预算")
            return False
        except Exception as exc:
            self.logger.exception(f"发送 AI 回复失败: {exc}")
            return False

    async def _mark_manual_required(
        self,
        context: Context,
        *,
        code: str,
        operator_message: str,
        alert_type: str,
        alert_title: str,
    ) -> None:
        """记录失败和告警，不产生任何买家可见消息。"""
        try:
            from database.operations_service import operations_service

            await asyncio.to_thread(
                operations_service.mark_result,
                context,
                handler="ai_handoff",
                status="transferred",
                success=True,
                transferred=True,
                outbound_content=None,
                error_message=f"{code}: {operator_message}",
            )
            kwargs = getattr(context, "kwargs", None)
            shop_id = str(getattr(kwargs, "shop_id", "") or "")
            await asyncio.to_thread(
                operations_service.create_alert,
                alert_type,
                alert_title,
                f"{operator_message} 消息已保留在会话中心，请人工处理。",
                shop_id=shop_id or None,
                severity="error",
            )
        except Exception as exc:
            self.logger.error(f"记录 AI 不可用状态失败: {exc}")
        await self.log_message(context, "已阻止自动回复并标记人工处理", f"code={code}")
