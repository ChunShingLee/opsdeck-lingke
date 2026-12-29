"""
Agent 配置模块

管理 Agent 的默认配置和运行时配置参数。内置 LLM 与 Hermes Agent
共用 OpenAI-compatible 客户端，但 Hermes 默认不启用。
"""
from __future__ import annotations

from typing import Any, Dict, List
from dataclasses import dataclass, field
from urllib.parse import urlparse

from config import get_config
from utils.logger_loguru import get_logger

logger = get_logger("AgentConfig")

# 默认参数
DEFAULT_DB_PATH = "./temp/agent.db"
DEFAULT_TOKEN_WINDOW = 131072
DEFAULT_COMPRESS_RATIO = 0.7
DEFAULT_RETAIN_COUNT = 10
DEFAULT_MAX_LOOPS = 5
DEFAULT_TEMPERATURE = 0.3
# 单条回复的全局超时兜底（秒）：超过此时长仍未出结果则放弃本轮 AI 回复，
# 交给上层转人工，避免买家被拖到上百秒。可通过 agent.reply_timeout_seconds 调整。
DEFAULT_REPLY_TIMEOUT_SECONDS = 30


@dataclass
class AgentConfig:
    """Agent 配置数据类。"""

    db_path: str = field(default_factory=lambda: get_config("db_path", DEFAULT_DB_PATH))
    token_window: int = DEFAULT_TOKEN_WINDOW
    compress_ratio: float = DEFAULT_COMPRESS_RATIO
    retain_count: int = DEFAULT_RETAIN_COUNT
    max_loops: int = DEFAULT_MAX_LOOPS
    temperature: float = DEFAULT_TEMPERATURE
    reply_timeout_seconds: int = field(
        default_factory=lambda: int(
            get_config("agent.reply_timeout_seconds", DEFAULT_REPLY_TIMEOUT_SECONDS)
            or DEFAULT_REPLY_TIMEOUT_SECONDS
        )
    )

    # 内置 LLM 配置
    model_name: str = field(default_factory=lambda: get_config("llm.model_name", "gpt-3.5-turbo"))
    api_key: str = field(default_factory=lambda: get_config("llm.api_key", ""))
    api_base: str = field(default_factory=lambda: get_config("llm.api_base", ""))

    # Agent 后端。升级后继续使用 builtin，只有管理员显式切换才走 Hermes。
    backend: str = field(default_factory=lambda: str(get_config("agent.backend", "builtin") or "builtin"))
    hermes_endpoint: str = field(
        default_factory=lambda: str(
            get_config("agent.hermes_endpoint", "http://127.0.0.1:8642/v1")
            or "http://127.0.0.1:8642/v1"
        )
    )
    hermes_api_key: str = field(default_factory=lambda: str(get_config("agent.hermes_api_key", "") or ""))
    hermes_model: str = field(
        default_factory=lambda: str(get_config("agent.hermes_model", "hermes-agent") or "hermes-agent")
    )

    # 兼容 config.json 的基础 Prompt；若数据库存在激活 PromptProfile，运行时会覆盖这些值。
    role_prompt: str = field(default_factory=lambda: str(get_config("prompt.role_prompt", "") or ""))
    tone: str = field(default_factory=lambda: str(get_config("prompt.tone", "") or ""))
    response_style: str = field(default_factory=lambda: str(get_config("prompt.response_style", "") or ""))
    language_policy: str = field(
        default_factory=lambda: str(get_config("prompt.language_policy", "") or "")
    )
    few_shot_examples: List[str] = field(
        default_factory=lambda: list(get_config("prompt.few_shot_examples", []) or [])
    )
    instructions: List[str] = field(default_factory=lambda: list(get_config("prompt.instructions", []) or []))
    forbidden_topics: List[str] = field(
        default_factory=lambda: list(get_config("prompt.forbidden_topics", []) or [])
    )
    handoff_rules: List[str] = field(default_factory=lambda: list(get_config("prompt.handoff_rules", []) or []))
    skills: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def effective_model_name(self) -> str:
        return self.hermes_model if self.backend == "hermes" else self.model_name

    @property
    def effective_api_base(self) -> str:
        return self.hermes_endpoint if self.backend == "hermes" else self.api_base

    @property
    def effective_api_key(self) -> str:
        # AsyncOpenAI 要求 api_key 非空；本地 Hermes 可配置为不校验 Key。
        if self.backend == "hermes":
            return self.hermes_api_key or "hermes-local"
        return self.api_key

    @classmethod
    def load_from_config(cls) -> "AgentConfig":
        config = cls()
        logger.debug(f"Agent 配置加载完成: backend={config.backend}")
        return config

    def validate(self) -> bool:
        """验证配置有效性，不发送网络请求。"""
        self.backend = str(self.backend or "builtin").strip().lower()
        if self.backend not in {"builtin", "hermes"}:
            logger.error("Agent backend 必须是 builtin 或 hermes")
            return False
        if self.backend == "hermes":
            parsed = urlparse(str(self.hermes_endpoint or "").strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                logger.error("Hermes endpoint 配置无效")
                return False
            if not str(self.hermes_model or "").strip():
                logger.error("Hermes model 未配置")
                return False
            return True
        if not str(self.api_key or "").strip():
            logger.error("LLM API 密钥未配置")
            return False
        if not str(self.model_name or "").strip():
            logger.error("LLM 模型未配置")
            return False
        return True
