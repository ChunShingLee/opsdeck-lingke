"""敏感词处置层：聚合检测器 + 转人工 + 审计记录。

与检测层解耦：检测器（core/sensitive_word/detector.py）是纯函数；
本服务负责把命中结果落到运营处置（转人工标记、audit_logs 记录原文与命中规则）。

处置动作：
- ``check_outbound``  AI 回复发送前检测；命中即应阻断发送并转人工（复用 ai_handoff）。
- ``check_inbound``   买家入站消息检测；命中只识别记录（写 audit_logs），不消费消息。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence

from utils.logger_loguru import get_logger

from .detector import (
    DIRECTION_INBOUND,
    DIRECTION_OUTBOUND,
    SensitiveHit,
    SensitiveWordDetector,
)
from .rules import BUILTIN_RULES

logger = get_logger("sensitive_word")

# audit_logs.action
ACTION_BLOCKED = "sensitive_word_blocked"   # AI 回复发送前被拦截
ACTION_DETECTED = "sensitive_word_detected"  # 买家消息命中（识别记录）

# audit_logs.resource_type
RESOURCE_TYPE_MESSAGE = "message"


def _kwargs_of(context) -> Any:
    return getattr(context, "kwargs", None)


def _kw_value(context, name: str, default: str = "") -> str:
    kw = _kwargs_of(context)
    if kw is None:
        return default
    if isinstance(kw, dict):
        value = kw.get(name, default)
    else:
        value = getattr(kw, name, default)
    return str(value or "")


class SensitiveWordService:
    """敏感词检测 + 处置门面。"""

    def __init__(self, detector: Optional[SensitiveWordDetector] = None):
        self._detector = detector or SensitiveWordDetector()
        self._custom_loaded = False

    # ------------------------------------------------------------------
    # 规则装配
    # ------------------------------------------------------------------
    @property
    def detector(self) -> SensitiveWordDetector:
        if not self._custom_loaded:
            self._custom_loaded = True
            try:
                self.reload_rules()
            except Exception as exc:  # 数据库未就绪时退回内置规则
                logger.warning(f"加载自定义敏感词规则失败，使用内置规则: {exc}")
        return self._detector

    def reload_rules(self) -> int:
        """重建检测器（内置 + DB 启用的自定义规则），返回规则总数。"""
        custom: List[Any] = []
        try:
            from database import db_manager

            custom = list(db_manager.get_enabled_custom_sensitive_rules() or [])
        except Exception as exc:
            logger.warning(f"读取自定义敏感词规则失败: {exc}")
        rules = list(BUILTIN_RULES) + custom
        self._detector = SensitiveWordDetector(rules)
        self._custom_loaded = True
        logger.info(f"敏感词规则已刷新，共 {len(rules)} 条（内置 {len(BUILTIN_RULES)} + 自定义 {len(custom)}）")
        return len(rules)

    # ------------------------------------------------------------------
    # 检测
    # ------------------------------------------------------------------
    def check_outbound(self, reply: str) -> List[SensitiveHit]:
        """AI 回复发送前检测；返回非空列表即应阻断。"""
        return self.detector.detect(reply, DIRECTION_OUTBOUND)

    def check_inbound(self, content: str) -> List[SensitiveHit]:
        """买家入站消息检测（识别记录用）。"""
        return self.detector.detect(content, DIRECTION_INBOUND)

    # ------------------------------------------------------------------
    # 处置：审计记录
    # ------------------------------------------------------------------
    def record_hits(
        self,
        context,
        text: str,
        hits: Sequence[SensitiveHit],
        *,
        direction: str = DIRECTION_OUTBOUND,
        action: str = ACTION_BLOCKED,
    ) -> None:
        """把命中规则 + 原文写入 audit_logs（异常不影响主流程）。"""
        if not hits:
            return
        shop_id = _kw_value(context, "shop_id") or None
        msg_id = _kw_value(context, "msg_id") or None
        detail: Dict[str, Any] = {
            "direction": direction,
            "categories": sorted({h.category for h in hits}),
            "rule_ids": [h.rule_id for h in hits],
            "rules": [h.to_dict() for h in hits],
            "original_text": text,
        }
        self._write_audit(
            action=action,
            resource_id=msg_id,
            shop_id=shop_id,
            detail=detail,
        )

    def _write_audit(
        self,
        *,
        action: str,
        resource_id: Optional[str],
        shop_id: Optional[str],
        detail: Dict[str, Any],
    ) -> None:
        try:
            from database import db_manager
            from database.models import AuditLog

            with db_manager.session_scope() as session:
                session.add(
                    AuditLog(
                        user_id=None,
                        username="system",
                        action=action,
                        resource_type=RESOURCE_TYPE_MESSAGE,
                        resource_id=str(resource_id) if resource_id else None,
                        shop_raw_id=str(shop_id) if shop_id else None,
                        detail=json.dumps(detail, ensure_ascii=False, default=str),
                    )
                )
        except Exception as exc:
            logger.warning(f"写入敏感词审计日志失败: {exc}")


# 模块级单例（与 operations_service 风格一致）
sensitive_word_service = SensitiveWordService()
