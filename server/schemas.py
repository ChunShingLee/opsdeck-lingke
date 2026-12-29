"""Pydantic request schemas for the management API."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

KEYWORD_MAX_LEN = 100
KEYWORD_IMPORT_LIMIT = 200

class BootstrapBody(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(default="系统所有者", max_length=120)
    password: str = Field(min_length=8, max_length=128)


class LoginBody(BaseModel):
    username: str
    password: str
    client_name: str = "web"


class UserBody(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    display_name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=128)
    role: str
    shop_ids: List[str] = []


class UserPatch(BaseModel):
    display_name: Optional[str] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    role: Optional[str] = None
    active: Optional[bool] = None
    shop_ids: Optional[List[str]] = None


class AccountLoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=255)
    headless: bool = False


class DsrSyncBody(BaseModel):
    shop_id: str = Field(default="all", max_length=100)


class ServiceDataSyncBody(BaseModel):
    shop_id: str = Field(default="all", max_length=100)


class PromotionSyncBody(BaseModel):
    shop_id: str = Field(default="all", max_length=100)


class BusinessDataSyncBody(BaseModel):
    shop_id: str = Field(default="all", max_length=100)


class CommerceSyncBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    page_size: int = Field(default=50, ge=1, le=100)
    pages: int = Field(default=1, ge=1, le=20)
    days: Optional[int] = Field(default=None, ge=1, le=90)
    appeal_kind: str = Field(default="aftersales", pattern="^(order|bad_order|aftersales|reconsideration)$")
    quick_search_type: int = Field(default=7, ge=0, le=100)


class EvidenceChecklistItem(BaseModel):
    label: str = Field(min_length=1, max_length=200)
    checked: bool = False


class CommerceWorkItemBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    workflow_status: str = Field(default="new", pattern="^(new|collecting_evidence|draft_ready|awaiting_official|official_submitted|closed|ignored)$")
    priority_override: Optional[str] = Field(default=None, pattern="^(urgent|high|medium|normal|low)$")
    assignee: Optional[str] = Field(default=None, max_length=120)
    next_action: Optional[str] = Field(default=None, max_length=500)
    draft_text: Optional[str] = Field(default=None, max_length=12000)
    internal_note: Optional[str] = Field(default=None, max_length=12000)
    evidence_checklist: List[EvidenceChecklistItem] = Field(default_factory=list, max_length=20)



class WorkbenchBatchItem(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)


class WorkbenchBatchBody(BaseModel):
    """Internal batch triage only — never platform confirm/result/submit."""
    items: List[WorkbenchBatchItem] = Field(min_length=1, max_length=50)
    assignee: Optional[str] = Field(default=None, max_length=120)
    priority_override: Optional[str] = Field(default=None, pattern="^(urgent|high|medium|normal|low)$")
    workflow_status: Optional[str] = Field(default=None, pattern="^(new|collecting_evidence|draft_ready|ignored)$")
    append_internal_note: Optional[str] = Field(default=None, max_length=2000)
    clear_assignee: bool = False
    clear_priority_override: bool = False


class CommercePreviewBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    action_type: str = Field(default="official_review", max_length=80)


class DiagnosisRunBody(BaseModel):
    shop_id: str = "all"
    days: int = Field(default=7, ge=1, le=90)
    create_actions: bool = True
    create_learning_proposals: Optional[bool] = None
    enhance: Optional[bool] = None
    source: Optional[str] = Field(default=None, pattern="^(rules|hermes|hybrid)$")


class ActionItemBody(BaseModel):
    shop_id: Optional[str] = None
    title: str = Field(min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=12000)
    category: str = Field(default="operations", max_length=60)
    collaboration_tier: str = Field(default="human_ai", pattern="^(auto|semi_auto|human_ai)$")
    status: str = Field(default="open", pattern="^(open|in_progress|done|dismissed)$")
    priority: str = Field(default="medium", pattern="^(urgent|high|medium|normal|low)$")
    priority_score: Optional[int] = Field(default=None, ge=0, le=200)
    suggested_action: Optional[str] = Field(default=None, max_length=500)
    draft_text: Optional[str] = Field(default=None, max_length=12000)
    assignee: Optional[str] = Field(default=None, max_length=120)
    evidence: Optional[list] = None
    source_type: str = Field(default="manual", max_length=40)
    source_id: Optional[str] = Field(default=None, max_length=160)


class ActionItemPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=12000)
    status: Optional[str] = Field(default=None, pattern="^(open|in_progress|done|dismissed)$")
    collaboration_tier: Optional[str] = Field(default=None, pattern="^(auto|semi_auto|human_ai)$")
    priority: Optional[str] = Field(default=None, pattern="^(urgent|high|medium|normal|low)$")
    priority_score: Optional[int] = Field(default=None, ge=0, le=200)
    suggested_action: Optional[str] = Field(default=None, max_length=500)
    draft_text: Optional[str] = Field(default=None, max_length=12000)
    assignee: Optional[str] = Field(default=None, max_length=120)


class WorkbenchSuggestBody(BaseModel):
    shop_id: str
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str
    accept_draft: bool = True
    enhance: Optional[bool] = None


class WorkbenchPlanBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    accept_draft: bool = True
    enhance: Optional[bool] = None


class WorkbenchConfirmBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    preview_key: str = Field(min_length=8, max_length=128)
    mark_action_done: bool = True


class WorkbenchResultBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    workflow_status: str = Field(pattern="^(official_submitted|closed|ignored)$")
    result_note: Optional[str] = Field(default=None, max_length=12000)


class WorkbenchAdvanceBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    step_id: Optional[str] = Field(default=None, max_length=80)
    note: Optional[str] = Field(default=None, max_length=500)
    mode: str = Field(default="single", pattern="^(single|until_human)$")
    ensure_plan: bool = True
    max_steps: int = Field(default=5, ge=1, le=8)
    enhance: Optional[bool] = None


class WorkbenchCaptureLearningBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    resource_type: str = Field(pattern="^(after_sales|ticket|appeal|reconsideration)$")
    external_id: str = Field(min_length=1, max_length=200)
    note: Optional[str] = Field(default=None, max_length=500)
    force: bool = False


class ProductKnowledgeSyncBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    full_sync: bool = False

class KnowledgeIngestUrlBody(BaseModel):
    shop_id: str
    url: str = Field(min_length=8, max_length=2000)
    instructions: str = Field(default="", max_length=5000)



class RuntimeBody(BaseModel):
    shop_id: str
    user_id: str


class ManualReplyBody(BaseModel):
    message_id: int
    content: str = Field(min_length=1, max_length=5000)


class TransferBody(BaseModel):
    message_id: int
    target_cs_uid: Optional[str] = None


class ConversationReadBody(BaseModel):
    shop_id: str = Field(min_length=1, max_length=100)
    buyer_uid: str = Field(min_length=1, max_length=160)


class ConversationReadAllBody(BaseModel):
    shop_id: str = Field(default="all", max_length=100)


class KnowledgeBody(BaseModel):
    shop_id: str
    knowledge_type: str = Field(default="cs", pattern="^(platform|product|cs)$")
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(default="", max_length=50000)
    tags: str = Field(default="", max_length=255)
    enabled: bool = True
    scope: str = Field(default="shop", pattern="^(global|shop)$")
    goods_id: Optional[int] = None
    price: Optional[str] = None
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    sold_quantity: Optional[int] = None
    thumb_url: Optional[str] = None
    specifications: Optional[str] = None


class KnowledgePatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    content: Optional[str] = Field(default=None, max_length=50000)
    tags: Optional[str] = Field(default=None, max_length=255)
    enabled: Optional[bool] = None
    scope: Optional[str] = Field(default=None, pattern="^(global|shop)$")
    goods_id: Optional[int] = None
    price: Optional[str] = None
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    sold_quantity: Optional[int] = None
    thumb_url: Optional[str] = None
    specifications: Optional[str] = None


class SettingsPatch(BaseModel):
    llm_model_name: Optional[str] = None
    llm_api_base: Optional[str] = None
    llm_api_key: Optional[str] = None
    feishu_enabled: Optional[bool] = None
    feishu_webhook_url: Optional[str] = None
    feishu_secret: Optional[str] = None
    notify_daily_report: Optional[bool] = None
    notify_alerts: Optional[bool] = None
    alert_min_severity: Optional[str] = None
    obsidian_enabled: Optional[bool] = None
    obsidian_vault_path: Optional[str] = None
    obsidian_root: Optional[str] = None
    auto_start_all: Optional[bool] = None
    auto_diagnosis_enabled: Optional[bool] = None
    auto_diagnosis_time: Optional[str] = None
    business_data_auto_sync_enabled: Optional[bool] = None
    business_data_sync_interval_minutes: Optional[int] = Field(default=None, ge=5, le=1440)
    daily_report_enabled: Optional[bool] = None
    daily_report_time: Optional[str] = None
    prompt_role_prompt: Optional[str] = None
    prompt_tone: Optional[str] = None
    prompt_response_style: Optional[str] = None
    prompt_language_policy: Optional[str] = None
    prompt_few_shot_examples: Optional[List[str]] = None
    prompt_instructions: Optional[List[str]] = None
    prompt_forbidden_topics: Optional[List[str]] = None
    prompt_handoff_rules: Optional[List[str]] = None
    agent_backend: Optional[str] = Field(default=None, pattern="^(builtin|hermes)$")
    hermes_endpoint: Optional[str] = None
    hermes_api_key: Optional[str] = None
    hermes_model: Optional[str] = None
    learning_enabled: Optional[bool] = None
    learning_auto_publish: Optional[bool] = None
    ops_enhance: Optional[bool] = None
    instant_reply_enabled: Optional[bool] = None
    instant_reply_message: Optional[str] = None
    instant_reply_scope: Optional[str] = None
    instant_reply_session_gap_minutes: Optional[int] = None
    auto_triage_enabled: Optional[bool] = None
    auto_triage_refund_threshold_yuan: Optional[float] = None
    auto_triage_after_sales_reasons: Optional[List[str]] = None
    auto_triage_ticket_types: Optional[List[str]] = None

    # 视觉模型（图片/视频分流识别）
    vision_enabled: Optional[bool] = None
    vision_model_name: Optional[str] = None
    vision_api_base: Optional[str] = None
    vision_api_key: Optional[str] = None
    vision_timeout_seconds: Optional[float] = None
    vision_download_timeout_seconds: Optional[float] = None
    vision_max_bytes: Optional[int] = None
    vision_classify_prompt: Optional[str] = None


class MessagingPlatformPatch(BaseModel):
    enabled: Optional[bool] = None
    notify_daily_report: Optional[bool] = None
    notify_alerts: Optional[bool] = None
    alert_min_severity: Optional[str] = Field(default=None, pattern="^(info|warning|error|critical)$")
    endpoint: Optional[str] = Field(default=None, max_length=2000)
    account: Optional[str] = Field(default=None, max_length=500)
    token: Optional[str] = Field(default=None, max_length=8000)
    secret: Optional[str] = Field(default=None, max_length=8000)
    clear_token: bool = False
    clear_secret: bool = False


class MessagingConnectInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class AgentConfigPatch(BaseModel):
    backend: Optional[str] = Field(default=None, pattern="^(builtin|hermes)$")
    hermes_endpoint: Optional[str] = None
    hermes_api_key: Optional[str] = None
    hermes_model: Optional[str] = None
    learning_enabled: Optional[bool] = None
    auto_publish: Optional[bool] = None
    ops_enhance: Optional[bool] = None


class PromptProfileBody(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    role_prompt: Optional[str] = Field(default=None, max_length=50000)
    tone: Optional[str] = Field(default=None, max_length=500)
    response_style: Optional[str] = Field(default=None, max_length=5000)
    language_policy: Optional[str] = Field(default=None, max_length=5000)
    few_shot_examples: Optional[List[str]] = None
    instructions: Optional[List[str]] = None
    forbidden_topics: Optional[List[str]] = None
    handoff_rules: Optional[List[str]] = None
    active: Optional[bool] = None


class SkillBody(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    content: Optional[str] = Field(default=None, max_length=100000)
    enabled: Optional[bool] = None
    risk_level: Optional[str] = Field(default=None, pattern="^(low|medium|high)$")
    source: Optional[str] = Field(default=None, max_length=40)
    trigger_phrases: Optional[List[str]] = None
    required_tools: Optional[List[str]] = None
    success_criteria: Optional[List[str]] = None
    priority: Optional[int] = Field(default=None, ge=0, le=1000)
    scope: Optional[str] = Field(default=None, max_length=80)


class LearningProposalBody(BaseModel):
    proposal_type: str = Field(pattern="^(prompt|skill|knowledge|platform_rule)$")
    title: str = Field(min_length=1, max_length=255)
    rationale: Optional[str] = Field(default=None, max_length=10000)
    current_content: Optional[str] = Field(default=None, max_length=100000)
    proposed_content: str = Field(min_length=1, max_length=100000)
    evidence: List[Any] = Field(default_factory=list)
    target_resource_id: Optional[str] = None


class LearningReviewBody(BaseModel):
    note: str = Field(default="", max_length=5000)


class AgentFeedbackBody(BaseModel):
    shop_id: Optional[str] = None
    message_record_id: Optional[int] = None
    feedback_type: str = Field(default="manual_correction", max_length=60)
    original_reply: Optional[str] = Field(default=None, max_length=50000)
    corrected_reply: Optional[str] = Field(default=None, max_length=50000)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class HermesProposalGenerateBody(BaseModel):
    proposal_type: str = Field(pattern="^(prompt|skill|knowledge|platform_rule)$")
    feedback_ids: List[int] = Field(default_factory=list, max_length=50)
    shop_id: Optional[str] = None
    target_resource_id: Optional[str] = None
    instructions: str = Field(default="", max_length=10000)
    limit: int = Field(default=20, ge=1, le=50)


class HermesHealthBody(BaseModel):
    endpoint: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None




class FeishuTestBody(BaseModel):
    webhook_url: Optional[str] = None
    secret: Optional[str] = None




class KeywordBody(BaseModel):
    keyword: str = Field(..., max_length=KEYWORD_MAX_LEN * 2)


class KeywordUpdateBody(BaseModel):
    keyword: str = Field(..., max_length=KEYWORD_MAX_LEN * 2)


class KeywordImportBody(BaseModel):
    text: str = Field(..., max_length=20000)


# ---------------------------------------------------------------------------
# 敏感词/违规拦截规则
# ---------------------------------------------------------------------------
SENSITIVE_RULE_MAX_LEN = 200
SENSITIVE_TRIGGERS_MAX_LEN = 500
SENSITIVE_IMPORT_LIMIT = 200


class SensitiveRuleBody(BaseModel):
    """新增自定义敏感词规则。"""

    rule_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=32)
    label: str = Field(..., min_length=1, max_length=64)
    kind: str = Field(..., pattern=r"^(keyword|contextual|regex)$")
    pattern: str = Field(..., min_length=1, max_length=SENSITIVE_RULE_MAX_LEN)
    triggers: Optional[str] = Field(None, max_length=SENSITIVE_TRIGGERS_MAX_LEN)
    enabled: bool = True


class SensitiveRuleUpdateBody(BaseModel):
    """更新自定义敏感词规则（仅提供需修改的字段）。"""

    category: Optional[str] = Field(None, min_length=1, max_length=32)
    label: Optional[str] = Field(None, min_length=1, max_length=64)
    kind: Optional[str] = Field(None, pattern=r"^(keyword|contextual|regex)$")
    pattern: Optional[str] = Field(None, min_length=1, max_length=SENSITIVE_RULE_MAX_LEN)
    triggers: Optional[str] = Field(None, max_length=SENSITIVE_TRIGGERS_MAX_LEN)
    enabled: Optional[bool] = None


class SensitiveRuleImportBody(BaseModel):
    """批量导入自定义关键词规则（每行一条：关键词，可选 || 分类||标签）。"""

    text: str = Field(..., max_length=20000)


class SensitiveRuleTestBody(BaseModel):
    """在线评测：给定一组文本，返回每条文本的命中/未命中明细。"""

    texts: List[str] = Field(..., min_length=1, max_length=200)
