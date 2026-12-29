"""
自定义 CustomerAgent 实现

完全自主实现，不依赖 Agno 框架。

本模块已重构，职责分离为：
- agent_config.py: 配置管理
- llm_client.py: LLM 客户端封装
- message_builder.py: 消息和 Prompt 构建
- tool_executor.py: 工具执行器
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

from Agent.bot import Bot

# 导入工具模块，触发 @agent_tool 装饰器注册
from Agent.CustomerAgent.tools import (
    send_goods_link,                  # noqa: F401  — 注册 send_goods_link 工具
    move_conversation,                 # noqa: F401  — 注册 transfer_conversation 工具
    get_product_list,                 # noqa: F401  — 注册 get_shop_products 工具
    get_product_knowledge,             # noqa: F401  — 注册 get_product_knowledge 工具
    get_delivery_time,                 # noqa: F401  — 注册 get_delivery_time 工具
    search_customer_service_knowledge,  # noqa: F401  — 注册 search_customer_service_knowledge 工具
)
from bridge.context import Context
from bridge.reply import Reply, ReplyType
from Agent.CustomerAgent.custom.session_manager import SessionManager
from Agent.CustomerAgent.custom.tool_decorator import get_tools_for_llm
from utils.logger_loguru import get_logger

# 导入重构后的模块
from Agent.CustomerAgent.custom.agent_config import (
    AgentConfig,
    DEFAULT_DB_PATH,
    DEFAULT_TOKEN_WINDOW,
    DEFAULT_COMPRESS_RATIO,
    DEFAULT_RETAIN_COUNT,
    DEFAULT_MAX_LOOPS,
    DEFAULT_TEMPERATURE,
)
from Agent.CustomerAgent.custom.llm_client import LLMClient, LLMResponse
from Agent.CustomerAgent.custom.message_builder import MessageBuilder
from Agent.CustomerAgent.custom.tool_executor import ToolExecutor, ToolResult
from Agent.CustomerAgent.custom.errors import AIReplyUnavailableError

logger = get_logger("CustomerAgent")


class CustomerAgent(Bot):
    """
    自定义客服 Agent

    核心循环：
    1. 加载历史消息
    2. 检查上下文压缩
    3. 构建 messages 列表
    4. 调用 LLM → 解析 tool_calls
    5. 并行执行工具 → 回传结果
    6. 循环直到无工具调用
    7. 返回最终回复

    职责已分离到子模块：
    - AgentConfig: 配置管理
    - LLMClient: LLM API 调用
    - MessageBuilder: 消息和 Prompt 构建
    - ToolExecutor: 工具执行
    - SessionManager: 会话管理（已有独立模块）
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        token_window: int = DEFAULT_TOKEN_WINDOW,
        compress_ratio: float = DEFAULT_COMPRESS_RATIO,
        retain_count: int = DEFAULT_RETAIN_COUNT,
        max_loops: int = DEFAULT_MAX_LOOPS,
        temperature: float = DEFAULT_TEMPERATURE,
    ):
        super().__init__()
        self._is_initialized = False

        # 配置参数
        self._config = AgentConfig(
            db_path=db_path or DEFAULT_DB_PATH,
            token_window=token_window,
            compress_ratio=compress_ratio,
            retain_count=retain_count,
            max_loops=max_loops,
            temperature=temperature,
        )

        # 子组件（延迟初始化）
        self._llm_client: Optional[LLMClient] = None
        self._message_builder: Optional[MessageBuilder] = None
        self._tool_executor: Optional[ToolExecutor] = None
        self._session_manager: Optional[SessionManager] = None
        self._tools: List[Dict[str, Any]] = []
        # Prompt/Skill 热加载缓存（秒）。失败时保留上次成功快照，fail-closed。
        self._runtime_refresh_interval_seconds = 30.0
        self._runtime_cache_loaded_at = 0.0
        self._runtime_cache_fingerprint = ""

        logger.info("CustomerAgent 实例创建成功")

    async def initialize_async(self) -> bool:
        """异步初始化 Agent"""
        if self._is_initialized:
            return True

        try:
            # 1. 从配置文件加载配置
            self._config = AgentConfig.load_from_config()

            # 2. 验证配置
            if not self._config.validate():
                raise AIReplyUnavailableError(
                    "AI 客服配置不完整，请先配置模型服务。",
                    code="configuration_invalid",
                )

            # 3. 初始化 LLM 客户端
            self._llm_client = LLMClient(
                api_key=self._config.effective_api_key,
                api_base=self._config.effective_api_base,
                model_name=self._config.effective_model_name,
                temperature=self._config.temperature,
            )
            await self._llm_client.initialize()

            # 4. 初始化会话管理器
            self._session_manager = SessionManager(
                db_path=self._config.db_path,
                token_window=self._config.token_window,
                compress_ratio=self._config.compress_ratio,
                retain_count=self._config.retain_count,
                model_name=self._config.effective_model_name,
            )

            # 5. 加载已审核 Prompt/Skill。治理存储异常时回退到 config.json，
            # 不能因为管理功能不可用就把内部错误发给买家。
            prompt = {
                "role_prompt": self._config.role_prompt,
                "tone": self._config.tone,
                "response_style": self._config.response_style,
                "language_policy": self._config.language_policy,
                "few_shot_examples": self._config.few_shot_examples,
                "instructions": self._config.instructions,
                "forbidden_topics": self._config.forbidden_topics,
                "handoff_rules": self._config.handoff_rules,
            }
            skills = []
            try:
                from database.agent_governance_service import AgentGovernanceService

                governance = AgentGovernanceService().runtime_context()
                if governance.get("prompt"):
                    # 仅对非空字段覆盖，避免历史空 PromptProfile 把 config.json 的
                    # 已配置人设、话术和禁答规则清空。
                    prompt.update({
                        key: value for key, value in governance["prompt"].items()
                        if value not in (None, "", [], {})
                    })
                skills = governance.get("skills", [])
            except Exception as exc:
                logger.warning(f"Agent 治理配置读取失败，使用基础配置: {type(exc).__name__}")

            # 6. 初始化消息构建器
            self._message_builder = MessageBuilder(
                role_prompt=str(prompt.get("role_prompt") or ""),
                tone=str(prompt.get("tone") or ""),
                response_style=str(prompt.get("response_style") or ""),
                language_policy=str(prompt.get("language_policy") or ""),
                few_shot_examples=list(prompt.get("few_shot_examples") or []),
                instructions=list(prompt.get("instructions") or []),
                forbidden_topics=list(prompt.get("forbidden_topics") or []),
                handoff_rules=list(prompt.get("handoff_rules") or []),
                skills=skills,
            )

            # 7. 初始化工具执行器
            self._tool_executor = ToolExecutor()

            # 8. 加载工具列表
            self._tools = get_tools_for_llm()
            self._llm_client.tools = self._tools
            tool_names = [t.get("function", {}).get("name", "unknown") for t in self._tools]
            logger.info(f"已加载 {len(self._tools)} 个工具: {tool_names}")

            self._is_initialized = True
            self._runtime_cache_loaded_at = time.monotonic()
            try:
                self._runtime_cache_fingerprint = self._runtime_fingerprint(
                    prompt, skills
                )
            except Exception:
                self._runtime_cache_fingerprint = ""
            logger.info(
                f"CustomerAgent 初始化成功: backend={self._config.backend}, "
                f"model={self._config.effective_model_name}"
            )
            return True

        except AIReplyUnavailableError:
            raise
        except Exception as e:
            logger.exception(f"CustomerAgent 初始化失败: {e}")
            raise AIReplyUnavailableError(
                "AI 客服初始化失败，请检查模型配置和服务状态。",
                code="initialization_failed",
            ) from e

    @staticmethod
    def _build_session_id(context: Context = None, query: str = "") -> str:
        """按买家维度构建会话 ID，避免把整店账号混成一条记忆。"""
        if context is not None and getattr(context, "kwargs", None) is not None:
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
        return f"fallback_{abs(hash(query or '')) % 100000}"

    async def async_reply(self, query: str, context: Context = None) -> Reply:
        """异步回复接口"""
        # 延迟初始化
        if not self._is_initialized:
            await self.initialize_async()

        try:
            session_id = self._build_session_id(context, query)
            if context is not None and getattr(context, "kwargs", None) is not None:
                dependencies = self._message_builder.build_dependencies(context)
            else:
                dependencies = {}

            # 加载历史并检查压缩
            history = self._session_manager.get_history(session_id)
            if self._session_manager.should_compress(session_id):
                logger.info(f"触发上下文压缩: session_id={session_id}")
                await self._compress_with_llm(session_id, history)

            # 先写入本轮买家消息，保证后续回复能看到完整对话，而不是只有 assistant 独白。
            user_saved = False
            if isinstance(query, str) and query.strip():
                user_saved = bool(
                    self._session_manager.add_message(
                        session_id=session_id,
                        role="user",
                        content=query.strip(),
                    )
                )

            # 热加载已审核 Prompt/Skill（廉价轮询；失败保留旧配置）
            await self._maybe_refresh_runtime_context()

            # 构建 messages
            messages = self._message_builder.build_messages(query, history, dependencies)

            # 执行 Agent 循环（带全局超时兜底，避免买家被拖到上百秒）
            timeout_seconds = max(5, int(getattr(self._config, "reply_timeout_seconds", 30) or 30))
            try:
                final_content = await asyncio.wait_for(
                    self._run_agent_loop(messages, dependencies),
                    timeout=timeout_seconds,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    f"Agent 回复超过 {timeout_seconds}s 全局超时，放弃本轮 AI 回复转人工: session_id={session_id}"
                )
                raise AIReplyUnavailableError(
                    "AI 回复超时，已转人工处理。",
                    code="reply_timeout",
                )

            if not final_content or not final_content.strip():
                raise AIReplyUnavailableError(
                    "模型没有生成可发送的回复内容。",
                    code="empty_reply",
                )

            final_content = final_content.strip()
            # 仅保存通过有效性检查、真正可发送的最终回复。
            self._session_manager.add_message(
                session_id=session_id,
                role="assistant",
                content=final_content,
            )
            if not user_saved and isinstance(query, str) and query.strip():
                logger.warning(f"买家消息未能写入会话历史: session_id={session_id}")
            return Reply(ReplyType.TEXT, final_content)

        except AIReplyUnavailableError:
            raise
        except Exception as e:
            logger.exception(f"CustomerAgent 回复失败: {e}")
            raise AIReplyUnavailableError(
                "AI 回复生成失败，请检查模型服务和运行日志。",
                code="reply_failed",
            ) from e


    @staticmethod
    def _runtime_fingerprint(prompt: Dict[str, Any], skills: List[Dict[str, Any]]) -> str:
        """生成 prompt/skills 变更指纹，用于跳过无意义重建。"""
        skill_bits = []
        for skill in skills or []:
            skill_bits.append(
                (
                    skill.get("id"),
                    skill.get("version"),
                    skill.get("enabled"),
                    skill.get("priority"),
                    skill.get("updated_at") or skill.get("name"),
                )
            )
        skill_bits.sort(key=lambda item: (str(item[0]), str(item[4])))
        prompt_bits = (
            prompt.get("id"),
            prompt.get("version"),
            prompt.get("updated_at"),
            prompt.get("role_prompt"),
            prompt.get("tone"),
            prompt.get("response_style"),
            prompt.get("language_policy"),
            tuple(prompt.get("few_shot_examples") or []),
            tuple(prompt.get("instructions") or []),
            tuple(prompt.get("forbidden_topics") or []),
            tuple(prompt.get("handoff_rules") or []),
        )
        return repr((prompt_bits, skill_bits))

    def _apply_runtime_prompt_skills(
        self,
        prompt: Dict[str, Any],
        skills: List[Dict[str, Any]],
    ) -> None:
        """用治理配置重建 MessageBuilder；不触碰 LLM/工具等其它组件。"""
        self._message_builder = MessageBuilder(
            role_prompt=str(prompt.get("role_prompt") or ""),
            tone=str(prompt.get("tone") or ""),
            response_style=str(prompt.get("response_style") or ""),
            language_policy=str(prompt.get("language_policy") or ""),
            few_shot_examples=list(prompt.get("few_shot_examples") or []),
            instructions=list(prompt.get("instructions") or []),
            forbidden_topics=list(prompt.get("forbidden_topics") or []),
            handoff_rules=list(prompt.get("handoff_rules") or []),
            skills=list(skills or []),
        )
        self._runtime_cache_fingerprint = self._runtime_fingerprint(prompt, skills)
        self._runtime_cache_loaded_at = time.monotonic()

    async def _maybe_refresh_runtime_context(self) -> None:
        """周期刷新已发布 Prompt/Skill。

        - 仅已初始化后调用
        - 读取失败：保留上次成功配置（fail-closed）
        - 内容未变：只更新时间戳，避免重建
        """
        if not self._is_initialized or self._message_builder is None:
            return
        now = time.monotonic()
        if (now - self._runtime_cache_loaded_at) < self._runtime_refresh_interval_seconds:
            return
        try:
            from database.agent_governance_service import AgentGovernanceService

            # runtime_context 是同步 DB 读取；放到线程避免阻塞事件循环
            governance = await asyncio.to_thread(AgentGovernanceService().runtime_context)
            prompt = {
                "role_prompt": self._config.role_prompt,
                "tone": self._config.tone,
                "response_style": self._config.response_style,
                "language_policy": self._config.language_policy,
                "few_shot_examples": self._config.few_shot_examples,
                "instructions": self._config.instructions,
                "forbidden_topics": self._config.forbidden_topics,
                "handoff_rules": self._config.handoff_rules,
            }
            if governance.get("prompt"):
                prompt.update({
                    key: value for key, value in governance["prompt"].items()
                    if value not in (None, "", [], {})
                })
            skills = list(governance.get("skills") or [])
            fingerprint = self._runtime_fingerprint(prompt, skills)
            if fingerprint == self._runtime_cache_fingerprint:
                self._runtime_cache_loaded_at = now
                return
            self._apply_runtime_prompt_skills(prompt, skills)
            logger.info(
                "CustomerAgent Prompt/Skill 热加载完成: skills=%s fingerprint_changed=1",
                len(skills),
            )
        except Exception as exc:
            # 保留旧 MessageBuilder；仅推迟下次刷新窗口，避免错误风暴。
            self._runtime_cache_loaded_at = now
            logger.warning(
                "CustomerAgent Prompt/Skill 热加载失败，继续使用缓存配置: %s",
                type(exc).__name__,
            )

    async def _run_agent_loop(
        self,
        messages: List[Dict[str, Any]],
        dependencies: Dict[str, Any],
    ) -> str:
        """
        Agent 循环核心

        调用 LLM → 检查 tool_calls → 并行执行工具 → 回传结果 → 循环
        """
        loop_count = 0

        while loop_count < self._config.max_loops:
            # 1. 调用 LLM
            try:
                response = await self._llm_client.chat(messages, tool_choice="auto")
            except Exception as e:
                logger.exception(f"LLM 调用失败: {e}")
                # 工具调用链中途失败时也不能发送半成品，更不能把 API 异常暴露给买家。
                raise AIReplyUnavailableError(
                    "模型服务调用失败，请检查 API 配置和服务状态。",
                    code="llm_request_failed",
                ) from e

            # 2. 解析响应
            if not response.has_tool_calls:
                # 无工具调用，返回内容
                content = response.content or ""
                messages.append({"role": "assistant", "content": content})
                return content

            # 3. 保存 assistant 消息（包含 tool_calls）
            assistant_msg = {
                "role": "assistant",
                "content": response.content or "",
                "tool_calls": [
                    {
                        "type": "function",
                        "id": tc.id,
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in response.tool_calls
                ],
            }
            messages.append(assistant_msg)

            # 4. 检查循环上限
            if loop_count >= self._config.max_loops - 1:
                logger.warning(f"工具调用达到上限 {self._config.max_loops}，强制结束循环")
                messages.append({
                    "role": "user",
                    "content": "[已达到最大工具调用次数，请基于已有信息给出最终回复。]",
                })
                try:
                    final_response = await self._llm_client.chat(messages)
                    return final_response.content or assistant_msg["content"]
                except Exception:
                    return assistant_msg["content"]

            # 5. 并行执行所有工具调用
            tool_results = await self._tool_executor.execute_parallel(
                response.tool_calls, dependencies
            )

            # 6. 将结果追加到消息列表
            for result in tool_results:
                messages.append(result.to_dict())

            loop_count += 1

        # 兜底
        return messages[-1].get("content", "")

    async def _compress_with_llm(
        self,
        session_id: str,
        history: List[Dict[str, Any]],
    ) -> None:
        """使用 LLM 生成摘要并压缩历史"""

        def summary_llm(messages: List[Dict[str, Any]]) -> str:
            """同步调用 LLM 生成摘要"""
            summary_prompt = (
                "请简洁地总结以下对话的要点，保留关键信息和用户意图。\n\n"
                f"对话内容（共 {len(messages)} 条消息）：\n"
                + "\n".join(
                    f"[{msg.get('role', 'unknown')}]: {msg.get('content', '')[:200]}"
                    for msg in messages
                    if msg.get("content")
                )
            )

            # 在线程中使用 asyncio.run 创建新的事件循环执行协程
            try:
                response = asyncio.run(
                    self._llm_client.chat(
                        messages=[
                            {"role": "system", "content": "你是一个对话摘要助手。请简洁地总结对话要点。"},
                            {"role": "user", "content": summary_prompt},
                        ],
                        tool_choice="none",
                    )
                )
                return response.content or "[摘要生成失败]"
            except RuntimeError:
                # 如果当前已有事件循环（某些环境中），降级为同步返回
                return "[对话历史摘要]"
            except Exception:
                return "[摘要生成失败]"

        self._session_manager.compress_history(session_id, summary_llm)
