"""Customer Agent 的可控失败类型。

这些异常只用于服务内部控制流，消息处理器必须拦截它们，绝不能把异常文字发送给买家。
"""

from __future__ import annotations


class AIReplyUnavailableError(RuntimeError):
    """当前无法安全生成买家回复。"""

    def __init__(self, operator_message: str, *, code: str = "ai_unavailable"):
        super().__init__(operator_message)
        self.operator_message = operator_message
        self.code = code
