"""即时回复处理器 — 新会话首条消息秒回欢迎语。

在 AIReplyHandler 之前执行：检测到新会话时立即发送配置的欢迎语，
然后返回 False（不消费消息），让 AI 继续生成完整回复。
这样买家在 1-2 秒内就能收到响应，满足平台回复时效要求。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict

from bridge.context import Context, ContextType
from .base import BaseHandler


class InstantReplyHandler(BaseHandler):
    """新会话即时回复（欢迎语）。"""

    # 只处理买家主动发来的消息类型
    TRIGGER_TYPES = {
        ContextType.TEXT,
        ContextType.GOODS_INQUIRY,
        ContextType.GOODS_SPEC,
        ContextType.ORDER_INFO,
        ContextType.IMAGE,
        ContextType.VIDEO,
        ContextType.EMOTION,
    }

    def __init__(self):
        super().__init__("InstantReplyHandler")

    def can_handle(self, context: Context) -> bool:
        return context.type in self.TRIGGER_TYPES

    async def handle(self, context: Context, metadata: Dict[str, Any]) -> bool:
        """检测新会话 → 秒回欢迎语 → 返回 False 让 AI 继续处理。"""
        try:
            if not self._is_enabled():
                return False

            session_id = self._build_session_id(context)
            if not session_id:
                return False

            if not self._should_greet(session_id):
                return False

            message = self._get_message()
            if not message:
                return False

            sent = await self._send(context, metadata, message)
            if sent:
                await self.log_message(context, "即时欢迎语已发送", f"session={session_id}")
            return False  # 不消费消息，AI 继续处理

        except Exception as exc:
            self.logger.warning(f"即时回复异常（不影响 AI 流程）: {exc}")
            return False

    # ------------------------------------------------------------------

    def _is_enabled(self) -> bool:
        from config import config
        return bool(config.get("instant_reply.enabled", True))

    def _get_message(self) -> str:
        from config import config
        return str(config.get("instant_reply.message", "") or "").strip()

    def _build_session_id(self, context: Context) -> str:
        """复用 CustomerAgent 的 session_id 格式。"""
        if context is None or getattr(context, "kwargs", None) is None:
            return ""
        kwargs = context.kwargs
        channel = ""
        if getattr(context, "channel_type", None) is not None:
            channel = str(getattr(context.channel_type, "value", context.channel_type) or "")
        shop_id = str(getattr(kwargs, "shop_id", "") or "")
        buyer_uid = str(
            getattr(kwargs, "from_uid", None)
            or getattr(kwargs, "buyer_uid", None)
            or ""
        )
        if channel and shop_id and buyer_uid:
            return f"{channel}:{shop_id}:{buyer_uid}"
        if channel and buyer_uid:
            return f"{channel}:{buyer_uid}"
        if buyer_uid:
            return f"buyer:{buyer_uid}"
        return ""

    def _should_greet(self, session_id: str) -> bool:
        """判断是否应该发送欢迎语。"""
        from config import config

        scope = str(config.get("instant_reply.scope", "new_session") or "new_session")

        try:
            from Agent.CustomerAgent.custom.session_manager import SessionManager
            sm = SessionManager()
        except Exception:
            return False

        if scope == "new_session":
            # 从未有过对话记录 → 新买家首次咨询
            count = sm.get_message_count(session_id)
            return count == 0

        # scope == "every_first"：超过 N 分钟未互动视为新会话
        gap_minutes = int(config.get("instant_reply.session_gap_minutes", 60) or 60)
        history = sm.get_history(session_id, limit=1)
        if not history:
            return True  # 无记录 = 新会话
        # 取最后一条消息时间
        last_msg = history[-1] if history else None
        if last_msg is None:
            return True
        last_time = getattr(last_msg, "timestamp", None)
        if last_time is None:
            return True
        if isinstance(last_time, str):
            try:
                last_time = datetime.fromisoformat(last_time)
            except Exception:
                return True
        cutoff = datetime.now() - timedelta(minutes=gap_minutes)
        return last_time < cutoff

    async def _send(self, context: Context, metadata: Dict[str, Any], message: str) -> bool:
        shop_id = metadata.get("shop_id")
        user_id = metadata.get("user_id")
        from_uid = metadata.get("from_uid")
        if not all([shop_id, user_id, from_uid]):
            return False
        try:
            from Channel.pinduoduo.utils.API.send_message import SendMessage
            result = SendMessage(shop_id, user_id).send_text(from_uid, message)
            return isinstance(result, dict) and bool(result.get("success"))
        except Exception as exc:
            self.logger.warning(f"即时回复发送失败: {exc}")
            return False
