"""
配置文件管理模块
获取config.json中的配置，提供配置访问接口
提供类型安全、线程安全的配置管理系统
支持配置验证
"""
import json
import threading
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Union
from contextlib import contextmanager
from pydantic import BaseModel, Field, field_validator, ConfigDict


class ModelType(str, Enum):
    """模型类型枚举"""
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    GEMINI = "gemini"
    KIMI = "kimi"
    CLAUDE = "claude"

class LLMConfig(BaseModel):
    """LLM 配置模型"""
    model_config = ConfigDict(arbitrary_types_allowed=True)
    model_name: str = Field(default="", description="模型名称")
    api_key: str = Field(default="", description="API密钥")
    api_base: str = Field(default="", description="API地址")


class BusinessHoursConfig(BaseModel):
    """营业时间配置模型"""
    start: str = Field(default="08:00", description="开始时间")
    end: str = Field(default="23:00", description="结束时间")

    @field_validator('start', 'end')
    @classmethod
    def validate_time_format(cls, v: str) -> str:
        """验证时间格式 HH:MM"""
        try:
            datetime.strptime(v, '%H:%M')
            return v
        except ValueError:
            raise ValueError('时间格式必须为HH:MM，例如08:00')

class PromptConfig(BaseModel):
    """提示词配置模型"""
    role_prompt: str = Field(
        default="你是{shop_name}的拼多多客服助手。",
        description="客服角色 Prompt",
    )
    tone: str = Field(default="专业、亲切、简洁", description="回复语气")
    response_style: str = Field(
        default="优先基于知识库回答；信息不足时先澄清，不编造承诺。",
        description="回复风格",
    )
    language_policy: str = Field(
        default="默认使用简体中文；客户明确使用其他语言时可跟随，但不得改变商品、售后和平台规则原意。",
        description="语言与术语策略",
    )
    few_shot_examples: list[str] = Field(default_factory=list, description="少样本回复示例")
    instructions: list[str] = Field(default_factory=list, description="行为指令")
    forbidden_topics: list[str] = Field(default_factory=list, description="禁答规则")
    handoff_rules: list[str] = Field(default_factory=list, description="转人工规则")


class AgentRuntimeConfig(BaseModel):
    """客服 Agent 运行后端配置。Hermes 默认关闭，避免升级后改变生产流量。"""

    backend: str = Field(default="builtin", description="builtin 或 hermes")
    hermes_endpoint: str = Field(
        default="http://127.0.0.1:8642/v1",
        description="Hermes OpenAI-compatible API 地址",
    )
    hermes_api_key: str = Field(default="", description="Hermes API 密钥")
    hermes_model: str = Field(default="hermes-agent", description="Hermes 模型名")

    @field_validator("backend")
    @classmethod
    def validate_backend(cls, value: str) -> str:
        value = str(value or "").strip().lower()
        if value not in {"builtin", "hermes"}:
            raise ValueError("Agent backend 必须是 builtin 或 hermes")
        return value

    @field_validator("hermes_endpoint")
    @classmethod
    def validate_hermes_endpoint(cls, value: str) -> str:
        from urllib.parse import urlparse

        value = str(value or "").strip().rstrip("/")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Hermes 地址必须是有效的 http/https URL")
        if parsed.username or parsed.password:
            raise ValueError("Hermes 地址不能包含用户名或密码")
        return value


class LearningConfig(BaseModel):
    """安全学习配置：当前版本只允许生成待审核建议。"""

    enabled: bool = Field(default=True, description="是否收集反馈并生成建议")
    proposal_only: bool = Field(default=True, description="仅生成审核提案")
    auto_publish: bool = Field(default=False, description="禁止自动发布")

    @field_validator("proposal_only")
    @classmethod
    def require_proposal_only(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("当前版本必须启用 proposal_only")
        return True

    @field_validator("auto_publish")
    @classmethod
    def forbid_auto_publish(cls, value: bool) -> bool:
        if value:
            raise ValueError("出于生产安全考虑，不允许启用自动发布")
        return False


class ObsidianConfig(BaseModel):
    """Obsidian 知识库对接配置"""
    enabled: bool = Field(default=True, description="是否启用 Obsidian 对接")
    vault_path: str = Field(default="", description="Obsidian 仓库绝对路径")
    root: str = Field(default="PDD客服", description="仓库内客服知识根目录")


class ReportsConfig(BaseModel):
    """运营日报配置"""
    enabled: bool = Field(default=True)
    daily_time: str = Field(default="09:00")

    @field_validator('daily_time')
    @classmethod
    def validate_report_time(cls, v: str) -> str:
        datetime.strptime(v, '%H:%M')
        return v


class AutomationConfig(BaseModel):
    """24 小时运行配置"""
    auto_start_all: bool = Field(default=False)
    prevent_sleep: bool = Field(default=True)
    auto_diagnosis_enabled: bool = Field(default=True, description="是否启用每日定时店铺诊断")
    auto_diagnosis_time: str = Field(default="08:30", description="每日自动诊断时间 HH:MM")

    @field_validator("auto_diagnosis_time")
    @classmethod
    def validate_auto_diagnosis_time(cls, v: str) -> str:
        datetime.strptime(v, "%H:%M")
        return v


class NotificationsConfig(BaseModel):
    """外部通知入口（当前仅支持飞书自定义机器人）。密钥仅本机保存。"""
    feishu_enabled: bool = Field(default=False, description="是否启用飞书自定义机器人通知")
    feishu_webhook_url: str = Field(default="", description="飞书机器人 Webhook URL")
    feishu_secret: str = Field(default="", description="飞书机器人签名密钥（可选）")
    notify_daily_report: bool = Field(default=True, description="日报生成后推送摘要")
    notify_alerts: bool = Field(default=True, description="关键告警推送")
    alert_min_severity: str = Field(default="warning", description="告警最低推送级别")

    @field_validator("alert_min_severity")
    @classmethod
    def validate_alert_min_severity(cls, value: str) -> str:
        text = str(value or "warning").strip().lower()
        if text not in {"info", "warning", "error", "critical"}:
            raise ValueError("告警最低级别必须是 info/warning/error/critical")
        return text

    @field_validator("feishu_webhook_url")
    @classmethod
    def validate_webhook(cls, value: str) -> str:
        value = str(value or "").strip()
        if not value:
            return ""
        from utils.feishu_notify import validate_feishu_webhook_url
        return validate_feishu_webhook_url(value)


class DsrConfig(BaseModel):
    """平台经典 DSR 采集配置（描述/物流/服务）。"""
    enabled: bool = Field(default=True, description="是否启用 DSR 采集")
    sync_interval_hours: float = Field(default=6.0, description="定时同步间隔（小时）")
    prefer_browser: bool = Field(default=True, description="优先使用浏览器会话采集")

    @field_validator("sync_interval_hours")
    @classmethod
    def validate_interval(cls, value: float) -> float:
        number = float(value)
        if number < 1:
            raise ValueError("DSR 同步间隔不能小于 1 小时")
        if number > 168:
            raise ValueError("DSR 同步间隔不能大于 168 小时")
        return number


class InstantReplyConfig(BaseModel):
    """新会话即时回复（欢迎语）：买家首条消息秒回，不等 LLM。"""
    enabled: bool = Field(default=True, description="是否启用即时回复")
    message: str = Field(
        default="亲亲，您好呀～欢迎光临本店！正在为您查看，请稍等一小会儿哦~",
        description="即时回复话术",
    )
    scope: str = Field(
        default="new_session",
        description="触发范围：new_session=新会话首条 / every_first=每次对话首条（含超时重新开聊）",
    )
    session_gap_minutes: int = Field(
        default=60,
        description="超过该分钟数未互动视为新会话（scope=every_first 时生效）",
    )

    @field_validator("scope")
    @classmethod
    def validate_scope(cls, v: str) -> str:
        if v not in ("new_session", "every_first"):
            raise ValueError("scope 必须是 new_session 或 every_first")
        return v

    @field_validator("session_gap_minutes")
    @classmethod
    def validate_gap(cls, v: int) -> int:
        if v < 5 or v > 1440:
            raise ValueError("会话间隔须在 5~1440 分钟之间")
        return v


class AutoTriageConfig(BaseModel):
    """售后工作台自动分诊：判定哪些售后/工单属于 AI 可自动处理的常规单。

    可自动 = 退款金额 ≤ 阈值 且 原因命中白名单 且 无处罚；
    即便可自动，涉及钱的平台操作（同意退款/官方提交）仍由人工最后确认。
    """
    enabled: bool = Field(default=True, description="是否启用自动分诊")
    refund_threshold_yuan: float = Field(
        default=50.0,
        description="售后自动处理的退款金额上限（元），超过则需人工",
    )
    after_sales_reasons: list = Field(
        default_factory=lambda: [
            "七天无理由", "不想要了", "拍错", "多拍", "协商一致",
            "未按约定时间发货", "缺货", "漏发", "发错货",
        ],
        description="售后自动处理的原因/子类型白名单（命中其一即可）",
    )
    ticket_types: list = Field(
        default_factory=list,
        description="工单自动处理的业务类型白名单；为空时工单默认需人工",
    )

    @field_validator("refund_threshold_yuan")
    @classmethod
    def validate_threshold(cls, v: float) -> float:
        if v < 0 or v > 100000:
            raise ValueError("退款阈值须在 0~100000 元之间")
        return float(v)


class ConfigModel(BaseModel):
    """配置模型"""
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="ignore")
    business_hours: BusinessHoursConfig = Field(
        default_factory=BusinessHoursConfig,
        description="营业时间配置"
    )
    llm: LLMConfig = Field(
        default_factory=LLMConfig,
        description="LLM配置"
    )
    prompt: PromptConfig = Field(
        default_factory=PromptConfig,
        description="提示词配置"
    )
    agent: AgentRuntimeConfig = Field(
        default_factory=AgentRuntimeConfig,
        description="Agent 运行后端",
    )
    learning: LearningConfig = Field(
        default_factory=LearningConfig,
        description="安全学习与审核",
    )
    db_path: str = Field(default="", description="数据库路径")
    obsidian: ObsidianConfig = Field(
        default_factory=ObsidianConfig,
        description="Obsidian 对接"
    )
    reports: ReportsConfig = Field(
        default_factory=ReportsConfig,
        description="运营日报"
    )
    automation: AutomationConfig = Field(
        default_factory=AutomationConfig,
        description="24小时自动化"
    )
    dsr: DsrConfig = Field(
        default_factory=DsrConfig,
        description="平台经典 DSR 采集"
    )
    notifications: NotificationsConfig = Field(
        default_factory=NotificationsConfig,
        description="飞书等外部通知"
    )
    instant_reply: InstantReplyConfig = Field(
        default_factory=InstantReplyConfig,
        description="新会话即时回复（欢迎语）"
    )
    auto_triage: AutoTriageConfig = Field(
        default_factory=AutoTriageConfig,
        description="售后工作台自动分诊"
    )



# 默认配置基础数据
config_base = {
    "business_hours": {
        "start": "08:00",
        "end": "23:00"
    },
    "llm": {
        "model_name": "",
        "api_key": "",
        "api_base": ""
    },
    "prompt": {
        "role_prompt": "你是{shop_name}的拼多多客服助手。",
        "tone": "专业、亲切、简洁",
        "response_style": "优先基于知识库回答；信息不足时先澄清，不编造承诺。",
        "language_policy": "默认使用简体中文；客户明确使用其他语言时可跟随，但不得改变商品、售后和平台规则原意。",
        "few_shot_examples": [],
        "instructions": [
            "1. 请用中文回复客户问题",
            "2. 当用户询问特定商品的信息、成分、使用方法、价格、规格等问题时，请优先使用 get_product_knowledge 工具获取商品详细知识，必须提供 goods_id（商品ID）和 shop_id（店铺ID）",
            "3. 当用户询问售后政策、物流信息、退换货规则、常见问题解答等非产品特定问题时，请使用 search_customer_service_knowledge 工具搜索客服知识，必须提供 query（搜索关键词）和 shop_id（店铺ID）",
            "4. 如果知识库中有相关信息，请根据知识库内容回答用户问题",
            "5. 如果知识库中没有相关信息，再根据已有知识回答或建议用户联系人工客服"
        ],
        "forbidden_topics": [
            "不得承诺平台规则或商家能力之外的退款、补偿、发货时效",
            "不得泄露店铺、买家、账号、Cookie、API Key 等敏感信息",
            "不得把内部异常、堆栈或模型配置错误原样发送给买家"
        ],
        "handoff_rules": [
            "买家明确要求人工客服时转人工",
            "涉及投诉升级、法律风险、人身安全或知识库无法确认的高风险问题时转人工"
        ]
    },
    "agent": {
        "backend": "builtin",
        "hermes_endpoint": "http://127.0.0.1:8642/v1",
        "hermes_api_key": "",
        "hermes_model": "hermes-agent"
    },
    "learning": {
        "enabled": True,
        "proposal_only": True,
        "auto_publish": False
    },
    "obsidian": {
        "enabled": True,
        "vault_path": "",
        "root": "PDD客服"
    },
    "reports": {
        "enabled": True,
        "daily_time": "09:00"
    },
    "automation": {
        "auto_start_all": False,
        "prevent_sleep": True,
        "auto_diagnosis_enabled": True,
        "auto_diagnosis_time": "08:30"
    },
    "notifications": {
        "feishu_enabled": False,
        "feishu_webhook_url": "",
        "feishu_secret": "",
        "notify_daily_report": True,
        "notify_alerts": True,
        "alert_min_severity": "warning"
    },
    "dsr": {
        "enabled": True,
        "sync_interval_hours": 6.0,
        "prefer_browser": True
    },
    "auto_triage": {
        "enabled": True,
        "refund_threshold_yuan": 50.0,
        "after_sales_reasons": [
            "七天无理由", "不想要了", "拍错", "多拍", "协商一致",
            "未按约定时间发货", "缺货", "漏发", "发错货"
        ],
        "ticket_types": []
    }
}



class ConfigError(Exception):
    """配置相关错误的基类"""
    pass


class ConfigFileNotFoundError(ConfigError):
    """配置文件未找到错误"""
    pass


class ConfigParseError(ConfigError):
    """配置文件解析错误"""
    pass


class ConfigValidationError(ConfigError):
    """配置验证错误"""
    pass


class Config:
    """
    线程安全的配置管理器

    特性：
    - 类型安全的配置访问
    - 配置验证
    - 线程安全
    - 异常处理完善
    """

    def __init__(
        self,
        config_path: Union[str, Path] = 'config.json',
        auto_create: bool = True
    ):
        """
        初始化配置类

        Args:
            config_path: 配置文件路径
            auto_create: 是否自动创建默认配置文件
        """
        self.config_path = Path(config_path)
        self.auto_create = auto_create

        # 线程安全锁
        self._lock = threading.RLock()

        # 配置缓存
        self._config: Optional[Dict[str, Any]] = None
        self._validated_config: Optional[ConfigModel] = None

        # 加载配置
        self.reload()

    def _load_config(self) -> Dict[str, Any]:
        """从文件加载配置"""
        if not self.config_path.exists():
            raise ConfigFileNotFoundError(f"配置文件不存在: {self.config_path}")

        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                config_data = json.load(f)

            # 验证配置格式
            validated_config = ConfigModel(**config_data)
            self._validated_config = validated_config

            return config_data
        except json.JSONDecodeError as e:
            raise ConfigParseError(f"配置文件格式错误: {e}")
        except Exception as e:
            raise ConfigValidationError(f"配置验证失败: {e}")

    def _create_default_config_file(self) -> None:
        """创建默认配置文件"""
        try:
            # 创建目录（如果不存在）
            self.config_path.parent.mkdir(parents=True, exist_ok=True)

            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(config_base, f, ensure_ascii=False, indent=4)

            print(f"已创建默认配置文件：{self.config_path}")
        except Exception as e:
            raise ConfigError(f"创建配置文件失败: {e}")

    def reload(self) -> Dict[str, Any]:
        """重新加载配置文件"""
        with self._lock:
            try:
                self._config = self._load_config()
                return self._config
            except ConfigFileNotFoundError:
                if self.auto_create:
                    self._create_default_config_file()
                    self._config = config_base.copy()
                    self._validated_config = ConfigModel(**config_base)
                    return self._config
                else:
                    raise
            except Exception as e:
                print(f"加载配置文件失败: {e}")
                # 使用默认配置
                self._config = config_base.copy()
                self._validated_config = ConfigModel(**config_base)
                return self._config

    def get(self, key: str, default: Any = None) -> Any:
        """
        获取配置项，支持点号分隔的嵌套访问

        Args:
            key: 配置键名，支持嵌套访问如 'llm.api_key'
            default: 默认值

        Returns:
            配置值
        """
        with self._lock:
            if self._config is None:
                return default

            try:
                keys = key.split('.')
                value = self._config

                for k in keys:
                    if isinstance(value, dict) and k in value:
                        value = value[k]
                    else:
                        return default

                return value
            except Exception:
                return default

    def get_model(self) -> ConfigModel:
        """获取验证后的配置模型"""
        with self._lock:
            return self._validated_config or ConfigModel()

    def __getitem__(self, key: str) -> Any:
        """支持使用字典方式访问配置"""
        return self.get(key)

    def __contains__(self, key: str) -> bool:
        """支持使用 in 操作符检查配置项是否存在"""
        with self._lock:
            if self._config is None:
                return False
            keys = key.split('.')
            value = self._config
            for k in keys:
                if not isinstance(value, dict) or k not in value:
                    return False
                value = value[k]
            return True

    def set(self, key: str, value: Any, save: bool = True) -> Any:
        """
        设置配置项

        Args:
            key: 配置项键名
            value: 配置项值
            save: 是否立即保存到文件，默认为True

        Returns:
            设置的值
        """
        with self._lock:
            if self._config is None:
                self._config = config_base.copy()

            # 解析嵌套键
            keys = key.split('.')
            current = self._config

            # 导航到目标位置
            for k in keys[:-1]:
                if k not in current:
                    current[k] = {}
                current = current[k]

            # 设置值
            current[keys[-1]] = value

            # 重新验证配置
            try:
                self._validated_config = ConfigModel(**self._config)
                if save:
                    self.save()
            except Exception as e:
                raise ConfigValidationError(f"设置配置项失败: {e}")

            return value

    def update(self, config_dict: Dict[str, Any], save: bool = False) -> Dict[str, Any]:
        """
        批量更新配置

        Args:
            config_dict: 包含多个配置项的字典
            save: 是否立即保存到文件，默认为False

        Returns:
            更新后的完整配置
        """
        with self._lock:
            if self._config is None:
                self._config = config_base.copy()

            # 深度合并配置
            merged_config = self._deep_merge(self._config, config_dict)

            try:
                self._validated_config = ConfigModel(**merged_config)
                self._config = merged_config
                if save:
                    self.save()
                return self._config
            except Exception as e:
                raise ConfigValidationError(f"批量更新配置失败: {e}")

    def save(self) -> bool:
        """将当前配置原子性地保存到文件（临时文件+重命名）"""
        with self._lock:
            if self._config is None:
                raise ConfigError("没有可保存的配置")

            try:
                # 创建目录（如果不存在）
                self.config_path.parent.mkdir(parents=True, exist_ok=True)

                # 使用临时文件 + 原子重命名，避免写入过程中崩溃导致配置文件损坏
                temp_path = self.config_path.with_suffix('.tmp')
                with open(temp_path, 'w', encoding='utf-8') as f:
                    json.dump(self._config, f, ensure_ascii=False, indent=4)

                # 原子重命名替换原文件
                temp_path.replace(self.config_path)
                return True
            except Exception as e:
                print(f"保存配置文件失败: {e}")
                # 清理临时文件（如果存在）
                try:
                    temp_path = self.config_path.with_suffix('.tmp')
                    if temp_path.exists():
                        temp_path.unlink()
                except Exception:
                    pass
                return False

    def _deep_merge(self, base: Dict[str, Any], update: Dict[str, Any]) -> Dict[str, Any]:
        """深度合并字典"""
        result = base.copy()

        for key, value in update.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value

        return result

    @contextmanager
    def atomic_update(self):
        """原子性更新配置的上下文管理器"""
        import copy
        original_config = copy.deepcopy(self._config) if self._config else None
        original_validated = copy.deepcopy(self._validated_config)
        try:
            yield self
            self.save()
        except Exception:
            # 回滚到原始配置
            if original_config is not None:
                self._config = original_config
                self._validated_config = original_validated
            raise

# 创建全局配置实例
config = Config()


# ==============================
# 便捷函数
# ==============================

def get_config(key: str, default: Any = None) -> Any:
    """全局便捷函数：获取配置项"""
    return config.get(key, default)


def set_config(key: str, value: Any, save: bool = False) -> Any:
    """全局便捷函数：设置配置项"""
    return config.set(key, value, save)


def reload_config() -> Dict[str, Any]:
    """全局便捷函数：重新加载配置"""
    return config.reload()


def save_config() -> bool:
    """全局便捷函数：保存配置"""
    return config.save()


def update_config(config_dict: Dict[str, Any], save: bool = False) -> Dict[str, Any]:
    """全局便捷函数：批量更新配置"""
    return config.update(config_dict, save)


def get_validated_config() -> ConfigModel:
    """全局便捷函数：获取验证后的配置模型"""
    return config.get_model()
