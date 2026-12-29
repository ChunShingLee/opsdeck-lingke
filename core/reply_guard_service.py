"""回复守卫处置层：聚合检测 + 审计记录（与检测层解耦）。

检测层 core/reply_guard.py 是纯函数；本服务负责把「内部指令/思考泄漏」命中结果
落到运营处置：写 audit_logs（记录命中短语、原文与剥离后文本），由 ai_handler
决定转人工与告警（复用 ai_handoff）。
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from utils.logger_loguru import get_logger

from .reply_guard import ReplyGuardResult, detect_internal_text

logger = get_logger("reply_guard")

# audit_logs.action
ACTION_INTERNAL_TEXT_BLOCKED = "internal_text_blocked"

# audit_logs.resource_type
RESOURCE_TYPE_MESSAGE = "message"


def _kw_value(context, name: str, default: str = "") -> str:
    kw = getattr(context, "kwargs", None)
    if kw is None:
        return default
    if isinstance(kw, dict):
        value = kw.get(name, default)
    else:
        value = getattr(kw, name, default)
    return str(value or "")


class ReplyGuardService:
    """回复守卫（think 剥离 + 指令措辞兜底）的检测与审计门面。"""

    def detect(self, reply: str) -> ReplyGuardResult:
        """检测一条 AI 草稿是否含内部思考/指令；blocked=True 即应拦截。"""
        return detect_internal_text(reply)

    def record_blocked(self, context, result: ReplyGuardResult) -> None:
        """把命中规则 + 原文 + 剥离后文本写入 audit_logs（异常不影响主流程）。"""
        if not result.blocked:
            return
        shop_id = _kw_value(context, "shop_id") or None
        msg_id = _kw_value(context, "msg_id") or None
        detail: Dict[str, Any] = result.to_audit_dict()
        detail.update(
            {
                "resource_id": msg_id,
                "shop_id": shop_id,
            }
        )
        try:
            from database import db_manager
            from database.models import AuditLog

            with db_manager.session_scope() as session:
                session.add(
                    AuditLog(
                        user_id=None,
                        username="system",
                        action=ACTION_INTERNAL_TEXT_BLOCKED,
                        resource_type=RESOURCE_TYPE_MESSAGE,
                        resource_id=str(msg_id) if msg_id else None,
                        shop_raw_id=str(shop_id) if shop_id else None,
                        detail=json.dumps(detail, ensure_ascii=False, default=str),
                    )
                )
        except Exception as exc:
            logger.warning(f"写入回复守卫审计日志失败: {exc}")


# 模块级单例（与 sensitive_word_service 风格一致）
reply_guard_service = ReplyGuardService()
