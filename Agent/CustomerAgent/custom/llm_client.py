"""
LLM 客户端模块

封装与 LLM API 的交互，提供类型安全的请求和响应处理。
瞬时故障会有限次重试；最终失败仍向上抛出，由 Agent 做 fail-closed。
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple, Type

try:
    from openai import AsyncOpenAI
except ImportError:
    raise ImportError("openai package is required: pip install openai>=1.109.1")

from utils.logger_loguru import get_logger
from utils.volcengine_models import ChatCompletionsRequest

logger = get_logger("LLMClient")

# 默认：首调 + 2 次重试；仅对瞬时错误退避。
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE_SECONDS = 0.4
DEFAULT_BACKOFF_CAP_SECONDS = 4.0


@dataclass
class LLMResponse:
    """LLM 响应封装"""
    content: Optional[str]
    tool_calls: Optional[List[Any]]
    raw_response: Any

    @property
    def has_tool_calls(self) -> bool:
        """是否有工具调用"""
        return self.tool_calls is not None and len(self.tool_calls) > 0


def _exception_status_code(exc: BaseException) -> Optional[int]:
    for attr in ("status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    if response is not None:
        for attr in ("status_code", "status"):
            value = getattr(response, attr, None)
            if isinstance(value, int):
                return value
    return None


def is_transient_llm_error(exc: BaseException) -> bool:
    """识别值得短暂重试的上游/网络瞬时错误。"""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True

    status = _exception_status_code(exc)
    if status in {408, 409, 425, 429, 500, 502, 503, 504, 529}:
        return True

    lowered = type(exc).__name__.lower()
    for token in (
        "timeout",
        "apiconnection",
        "ratelimit",
        "internalserver",
        "serviceunavailable",
        "remoteprotocol",
        "connecterror",
        "readtimeout",
        "writetimeout",
        "pooltimeout",
        "temporarilyunavailable",
    ):
        if token in lowered:
            return True

    message = str(exc).lower()
    transient_fragments = (
        "timeout",
        "timed out",
        "connection reset",
        "connection aborted",
        "temporarily unavailable",
        "try again",
        "rate limit",
        "overloaded",
        "502",
        "503",
        "504",
        "429",
    )
    return any(fragment in message for fragment in transient_fragments)


class LLMClient:
    """LLM 客户端封装"""

    def __init__(
        self,
        api_key: str,
        api_base: str,
        model_name: str,
        temperature: float,
        tools: Optional[List[Dict[str, Any]]] = None,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        backoff_cap_seconds: float = DEFAULT_BACKOFF_CAP_SECONDS,
    ):
        """
        初始化 LLM 客户端

        Args:
            api_key: API 密钥
            api_base: API 基础地址
            model_name: 模型名称
            temperature: 温度参数
            tools: 可用工具列表
            max_attempts: 单次 chat 最大尝试次数（含首次）
            backoff_base_seconds: 指数退避基数
            backoff_cap_seconds: 退避上限
        """
        self.api_key = api_key
        self.api_base = api_base
        self.model_name = model_name
        self.temperature = temperature
        self.tools = tools or []
        self.max_attempts = max(1, int(max_attempts or DEFAULT_MAX_ATTEMPTS))
        self.backoff_base_seconds = float(backoff_base_seconds)
        self.backoff_cap_seconds = float(backoff_cap_seconds)

        self._client: Optional[AsyncOpenAI] = None

    async def initialize(self) -> None:
        """初始化 OpenAI 客户端"""
        self._client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.api_base or None,
            timeout=45.0,
        )
        logger.debug(f"LLM 客户端初始化成功: model={self.model_name}")

    def _backoff_seconds(self, attempt_index: int) -> float:
        # attempt_index: 0 after first failure
        exp = self.backoff_base_seconds * (2 ** attempt_index)
        jitter = random.uniform(0, min(0.25, self.backoff_base_seconds))
        return min(self.backoff_cap_seconds, exp + jitter)

    async def chat(
        self,
        messages: List[Dict[str, Any]],
        tool_choice: str = "auto",
        *,
        max_attempts: Optional[int] = None,
    ) -> LLMResponse:
        """
        发送聊天请求到 LLM

        瞬时错误会做有限次重试；认证/参数等硬错误立即失败。
        最终仍失败时原样抛出，由上层转为 AIReplyUnavailableError 并阻断发送。
        """
        if not self._client:
            raise RuntimeError("LLM 客户端未初始化，请先调用 initialize()")

        attempts = max(1, int(max_attempts if max_attempts is not None else self.max_attempts))

        # 1. 构建请求参数字典
        request_dict: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": self.temperature,
        }

        if self.tools:
            request_dict["tools"] = self.tools
            request_dict["tool_choice"] = tool_choice

        # youyangai / DeepSeek-V4-Flash：默认思考链路会返回 choices=null 或空 content
        # 实测需显式关闭 thinking，否则客服链路会空回/极慢。
        create_kwargs: Dict[str, Any] = {}
        model_l = str(self.model_name or "").lower()
        if "deepseek" in model_l and "flash" in model_l:
            create_kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

        # 2. 使用 Pydantic 模型验证请求参数（验证失败不重试）
        try:
            validated_request = ChatCompletionsRequest(**request_dict)
            logger.debug("请求参数验证通过")
        except Exception as e:
            logger.error(f"请求参数验证失败: {e}")
            raise

        # 3. 调试日志：输出发送给 LLM 的消息（限制内容长度，避免泄露敏感信息）
        logger.debug(f"发送给 LLM 的消息数: {len(messages)}")
        for i, msg in enumerate(messages):
            role = msg.get("role", "unknown")
            content = str(msg.get("content", ""))
            logger.debug(f"消息 {i} [{role}]: 长度={len(content)}")

        last_error: Optional[BaseException] = None
        for attempt in range(1, attempts + 1):
            try:
                response = await self._client.chat.completions.create(
                    **validated_request.model_dump(exclude_none=True),
                    **create_kwargs,
                )
                message = response.choices[0].message

                if response.usage:
                    logger.debug(
                        f"使用了 {response.usage.total_tokens} tokens "
                        f"(prompt: {response.usage.prompt_tokens}, "
                        f"completion: {response.usage.completion_tokens})"
                    )

                if message.tool_calls:
                    tool_names = [tc.function.name for tc in message.tool_calls]
                    logger.info(f"LLM 决定调用工具: {tool_names}")
                else:
                    logger.debug(f"LLM 直接回复: {str(message.content)[:200]}...")

                if attempt > 1:
                    logger.info(f"LLM 调用在第 {attempt}/{attempts} 次尝试成功")

                return LLMResponse(
                    content=message.content,
                    tool_calls=message.tool_calls,
                    raw_response=response,
                )
            except Exception as exc:
                last_error = exc
                transient = is_transient_llm_error(exc)
                if (not transient) or attempt >= attempts:
                    if attempt > 1:
                        logger.error(
                            f"LLM 调用最终失败 attempt={attempt}/{attempts} "
                            f"transient={transient}: {type(exc).__name__}: {exc}"
                        )
                    raise
                delay = self._backoff_seconds(attempt - 1)
                logger.warning(
                    f"LLM 瞬时失败，将重试 attempt={attempt}/{attempts} "
                    f"delay={delay:.2f}s error={type(exc).__name__}: {exc}"
                )
                await asyncio.sleep(delay)

        assert last_error is not None
        raise last_error
