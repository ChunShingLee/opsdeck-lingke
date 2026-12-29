"""敏感词/违规入站检测处理器。

只做"识别 + 记录"（写 audit_logs），不消费消息、不拦截、不转人工：
买家主动提出加微信 / QQ / 手机号 / 线下交易等行为需要被识别并记录，
但消息本身仍应继续走后续处理器（AI 回复 / 转人工关键词）。

与 AI 回复的"发送前拦截"互补：
- outbound（AI 回复）：命中 -> 阻断发送 + 转人工（core/sensitive_word/service.py + ai_handler）。
- inbound（买家消息）：命中 -> 记录审计，消息继续流转。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

from bridge.context import Context, ContextType
from utils.logger_loguru import get_logger

from .base import BaseHandler


class SensitiveWordInboundHandler(BaseHandler):
    """检测买家入站消息中的敏感表达并记录审计，不消费消息。"""

    def __init__(self):
        super().__init__("SensitiveWordInboundHandler")
        self.logger = get_logger("SensitiveWordInboundHandler")

    def can_handle(self, context: Context) -> bool:
        if context.type != ContextType.TEXT:
            return False
        content = getattr(context, "content", None)
        return bool(content) and isinstance(content, str) and content.strip() != ""

    async def handle(self, context: Context, metadata: Dict[str, Any]) -> bool:
        """命中则记录审计；始终返回 False（不消费消息，交给后续处理器）。"""
        try:
            from core.sensitive_word.service import ACTION_DETECTED, sensitive_word_service

            content = str(context.content or "")
            hits = await asyncio.to_thread(sensitive_word_service.check_inbound, content)
            if not hits:
                return False
            await asyncio.to_thread(
                sensitive_word_service.record_hits,
                context,
                content,
                hits,
                direction="inbound",
                action=ACTION_DETECTED,
            )
            self.logger.info(
                f"买家消息命中敏感词/违规拦截规则（{len(hits)} 条），已记录审计，消息继续流转"
            )
            return False
        except Exception as exc:
            self.logger.warning(f"敏感词入站检测异常（不影响消息流转）: {exc}")
            return False
