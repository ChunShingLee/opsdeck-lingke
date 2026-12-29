"""FastAPI 统一管理服务。"""

from __future__ import annotations

import os
import asyncio
import json
from datetime import datetime, timedelta
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, urlunparse
from urllib.request import Request as URLRequest, urlopen

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from config import config
from core.di_container import configure_standard_services

configure_standard_services(config)

from core.runtime_manager import RuntimeReadinessError, runtime_manager
from core.di_container import container
from database import db_manager
from database.operations_service import operations_service
from database.service_data_service import service_data_service

from utils.feishu_notify import (
    maybe_notify_alert,
    maybe_notify_daily_report,
    public_notification_settings,
    send_test_message,
    validate_feishu_webhook_url,
)
from database.commerce_service import commerce_service
from database.diagnosis_service import diagnosis_service
from database.models import DailyReport
from database.knowledge_service import KnowledgeService
from database.knowledge_ingest_service import KnowledgeIngestService
from database.product_sync import ProductSyncService
from database.agent_governance_service import AgentGovernanceService
from database.legacy_knowledge_service import LegacySQLiteKnowledgeReader
from server.rbac import filter_shop_ids, has_permission, permissions_for
from server.repository import admin_repository
from utils.obsidian_bridge import ObsidianBridge, load_obsidian_config
from utils.credential_store import CredentialStoreError
from Channel.pinduoduo.pdd_login import PDDLoginError, login_pdd
from Channel.pinduoduo.utils.API.commerce_manager import CommerceAPIError, CommerceManager
from Agent.CustomerAgent.custom.hermes_learning import HermesLearningClient, HermesProposalError

ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"
security = HTTPBearer(auto_error=False)
app = FastAPI(title="PDD Operations API", version="2.1.0")
_background_task: Optional[asyncio.Task] = None
_account_login_lock = asyncio.Lock()
_product_knowledge_sync_lock = asyncio.Lock()


def _parse_hhmm(value: str, default_hour: int = 0, default_minute: int = 0) -> tuple[int, int]:
    """Parse HH:MM; invalid values fall back to defaults (fail-closed schedule)."""
    try:
        hh, mm = [int(x) for x in str(value or "").split(":", 1)]
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except Exception:
        pass
    return default_hour, default_minute


def maybe_run_scheduled_diagnosis(
    *,
    now: Optional[datetime] = None,
    last_diagnosis_date: Optional[str] = None,
    enabled: Optional[bool] = None,
    target_time: Optional[str] = None,
    run_diagnose: bool = True,
) -> Dict[str, Any]:
    """Run once-daily shop diagnosis when due.

    Returns a small status dict so the automation loop and unit tests can share logic.
    Never auto-submits platform workbench actions; only diagnosis + action drafts + proposals.
    """
    now = now or datetime.now()
    today = now.date().isoformat()
    if enabled is None:
        enabled = bool(config.get("automation.auto_diagnosis_enabled", True))
    if not enabled:
        return {
            "ran": False,
            "skipped": "disabled",
            "last_diagnosis_date": last_diagnosis_date,
        }
    if last_diagnosis_date == today:
        return {
            "ran": False,
            "skipped": "already_ran_today",
            "last_diagnosis_date": last_diagnosis_date,
        }
    if target_time is None:
        target_time = str(config.get("automation.auto_diagnosis_time", "08:30"))
    hh, mm = _parse_hhmm(target_time, 8, 30)
    if (now.hour, now.minute) < (hh, mm):
        return {
            "ran": False,
            "skipped": "before_schedule",
            "last_diagnosis_date": last_diagnosis_date,
            "target_time": f"{hh:02d}:{mm:02d}",
        }

    result: Dict[str, Any] = {}
    if run_diagnose:
        result = diagnosis_service.diagnose_shop(
            shop_id="all",
            days=7,
            actor="scheduler",
            source="rules",
            create_actions=True,
            create_learning_proposals=None,
            enhance=None,
        )
    findings_n = len(result.get("findings") or [])
    actions_n = int(result.get("actions_created_count") or 0)
    proposals_n = int(result.get("proposals_created_count") or 0)
    actionable = [
        f
        for f in (result.get("findings") or [])
        if str(f.get("code") or "") not in {"", "healthy"}
    ]
    urgent = [
        f
        for f in actionable
        if str(f.get("priority") or "") in {"urgent", "high"}
    ]
    alert_created = None
    if urgent:
        alert_created = create_operational_alert(
            "diagnosis",
            f"定时诊断发现 {len(urgent)} 项高优问题",
            (
                f"{result.get('summary') or ''} "
                f"待办 {actions_n} · 学习提案 {proposals_n}。"
                "请在看板「诊断与行动」处理，高风险勿自动提交平台。"
            ).strip(),
            severity="warning",
        )
    elif actionable:
        alert_created = create_operational_alert(
            "diagnosis",
            f"定时诊断完成：{findings_n} 项发现",
            (
                f"{result.get('summary') or ''} "
                f"新建待办 {actions_n} · 学习提案 {proposals_n}。"
            ).strip(),
            severity="info",
        )
    return {
        "ran": True,
        "last_diagnosis_date": today,
        "findings_count": findings_n,
        "actions_created_count": actions_n,
        "proposals_created_count": proposals_n,
        "actionable_count": len(actionable),
        "urgent_count": len(urgent),
        "alert": alert_created,
        "result": result,
    }


def create_operational_alert(
    alert_type: str,
    title: str,
    detail: str = "",
    *,
    shop_id=None,
    severity: str = "warning",
    notify: bool = True,
):
    """Create an in-app alert and optionally fan-out to Feishu (fail-closed)."""
    alert_id = operations_service.create_alert(
        alert_type, title, detail, shop_id=shop_id, severity=severity,
    )
    if notify and alert_id is not None:
        try:
            maybe_notify_alert(
                config,
                title=title,
                detail=detail,
                severity=severity,
                alert_type=alert_type,
                shop_id=shop_id,
            )
        except Exception:
            pass
    return alert_id


async def service_automation_loop():
    """API 服务常驻后负责自动恢复店铺、DSR 同步、定时诊断和每日运营报告。"""
    auto_started = False
    last_report_date: Optional[str] = None
    last_diagnosis_date: Optional[str] = None
    last_dsr_sync_at: Optional[datetime] = None
    while True:
        try:
            if not auto_started and config.get("automation.auto_start_all", False):
                # 给数据库和网络栈留出启动时间；不要求 PyQt 客户端存在
                await asyncio.sleep(2)
                await asyncio.to_thread(runtime_manager.start_all)
                auto_started = True
            if config.get("dsr.enabled", True):
                interval_hours = float(config.get("dsr.sync_interval_hours", 6) or 6)
                interval_hours = max(1.0, interval_hours)
                due = (
                    last_dsr_sync_at is None
                    or (datetime.now() - last_dsr_sync_at).total_seconds() >= interval_hours * 3600
                )
                if due:
                    prefer_browser = bool(config.get("dsr.prefer_browser", True))
                    result = await asyncio.to_thread(
                        operations_service.sync_all_dsr,
                        prefer_browser=prefer_browser,
                        delay_seconds=1.5,
                    )
                    last_dsr_sync_at = datetime.now()
                    ok = int(result.get("ok") or 0)
                    failed = int(result.get("failed") or 0)
                    total = int(result.get("total") or 0)
                    if failed > 0 and ok == 0 and total > 0:
                        create_operational_alert(
                            "dsr",
                            "定时店铺评分同步全部失败",
                            f"共 {total} 店，失败 {failed}。将按间隔重试；也可在三端手动点「同步店铺评分」。",
                            severity="warning",
                        )
                    elif ok > 0:
                        # 有成功快照时清掉「全部失败」类定时告警
                        operations_service.resolve_alerts_by_type(
                            "dsr", title_contains="定时"
                        )
            diag_status = await asyncio.to_thread(
                maybe_run_scheduled_diagnosis,
                last_diagnosis_date=last_diagnosis_date,
            )
            if diag_status.get("ran"):
                last_diagnosis_date = diag_status.get("last_diagnosis_date") or last_diagnosis_date
            if config.get("reports.enabled", True):
                now = datetime.now()
                target = str(config.get("reports.daily_time", "09:00"))
                try:
                    hh, mm = [int(x) for x in target.split(":", 1)]
                except Exception:
                    hh, mm = 9, 0
                today = date.today().isoformat()
                if last_report_date != today and (now.hour, now.minute) >= (hh, mm):
                    obs = load_obsidian_config(config)
                    report_result = await asyncio.to_thread(
                        operations_service.generate_daily_report,
                        report_date=date.today(), shop_id="all",
                        vault_path=obs.get("vault_path") if obs.get("enabled") else None,
                        root=obs.get("root", "PDD客服"),
                    )
                    last_report_date = today
                    try:
                        await asyncio.to_thread(maybe_notify_daily_report, config, report_result or {})
                    except Exception:
                        pass
        except asyncio.CancelledError:
            break
        except Exception as exc:
            create_operational_alert("system", "后台自动化任务异常", str(exc), severity="error")
        await asyncio.sleep(60)


@app.on_event("startup")
async def startup_automation():
    global _background_task
    if _background_task is None or _background_task.done():
        _background_task = asyncio.create_task(service_automation_loop())


@app.on_event("shutdown")
async def shutdown_automation():
    global _background_task
    if _background_task:
        _background_task.cancel()
        await asyncio.gather(_background_task, return_exceptions=True)
        _background_task = None
    await asyncio.to_thread(runtime_manager.stop_all)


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


def bearer_token(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录")
    return credentials.credentials


def current_user(token: str = Depends(bearer_token)) -> Dict[str, Any]:
    user = admin_repository.user_by_token(token)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期")
    return user


def require(permission: str):
    def dependency(user=Depends(current_user)):
        if not has_permission(user["role"], permission):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无此操作权限")
        return user
    dependency.required_permissions = (permission,)
    dependency.permission_mode = "all"
    return dependency


def require_any(*permissions: str):
    def dependency(user=Depends(current_user)):
        if not any(has_permission(user["role"], permission) for permission in permissions):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无此操作权限")
        return user
    dependency.required_permissions = tuple(permissions)
    dependency.permission_mode = "any"
    return dependency


COMMERCE_RESOURCE_PERMISSIONS = {
    "after_sales": {"read": "aftersales.read", "manage": "aftersales.manage"},
    "ticket": {"read": "ticket.read", "manage": "ticket.manage"},
    "appeal": {"read": "appeal.read", "manage": "appeal.manage"},
    "reconsideration": {"read": "appeal.read", "manage": "appeal.manage"},
}


def require_commerce_resource_permission(user: Dict[str, Any], resource_type: str, action: str) -> None:
    permission = COMMERCE_RESOURCE_PERMISSIONS.get(resource_type, {}).get(action)
    if not permission:
        raise HTTPException(status_code=400, detail="未知售后资源类型")
    if not has_permission(user["role"], permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无此操作权限")


def allowed_shops(user: Dict[str, Any], requested: Optional[str] = None):
    allowed = filter_shop_ids(user["role"], user.get("shop_ids", []), requested)
    if requested and requested != "all" and allowed == set():
        raise HTTPException(status_code=403, detail="未授权该店铺")
    return allowed


def resolve_db_shop_id(shop_raw_id: str) -> int:
    shop = db_manager.get_shop("pinduoduo", str(shop_raw_id))
    if not shop:
        raise HTTPException(404, "店铺不存在")
    return int(shop["id"])


def commerce_account_for_shop(shop_raw_id: str) -> Dict[str, Any]:
    """Pick one credential-backed account without exposing its username or secrets."""
    for row in db_manager.get_all_accounts_with_details() or []:
        if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
            continue
        if str(row.get("shop_id")) != str(shop_raw_id):
            continue
        account = db_manager.get_account("pinduoduo", str(shop_raw_id), str(row.get("user_id")))
        if account and account.get("credentials_available") and account.get("cookies"):
            return account
    raise HTTPException(409, "该店铺没有可用的拼多多登录态，请先在店铺与账号中重新验证")


def sync_commerce_resource(resource: str, body: CommerceSyncBody) -> Dict[str, Any]:
    account = commerce_account_for_shop(body.shop_id)
    manager = CommerceManager(shop_id=str(body.shop_id), user_id=str(account["user_id"]))
    fetched: List[Dict[str, Any]] = []
    started_at = datetime.now()
    order_filters: Optional[Dict[str, Any]] = None
    if resource == "orders" and body.days:
        end = datetime.now()
        start = end - timedelta(days=body.days)
        order_filters = {
            "groupStartTime": int(start.timestamp()),
            "groupEndTime": int(end.timestamp()),
        }
    try:
        for page in range(1, body.pages + 1):
            if resource == "orders":
                result = manager.list_orders(page=page, page_size=body.page_size, filters=order_filters)
            elif resource == "after_sales":
                result = manager.list_after_sales(page=page, page_size=body.page_size, quick_search_type=body.quick_search_type)
            elif resource == "tickets":
                result = manager.list_work_orders(page=page, page_size=body.page_size)
            elif resource == "appeals":
                result = manager.list_appeals(page=page, page_size=body.page_size, kind=body.appeal_kind)
            else:
                raise ValueError("未知同步资源")
            fetched.extend(result.get("items") or [])
            if not result.get("has_more"):
                break
        if resource == "orders":
            stored = commerce_service.upsert_orders(body.shop_id, fetched)
        elif resource == "after_sales":
            stored = commerce_service.upsert_after_sales(body.shop_id, fetched)
        elif resource == "tickets":
            stored = commerce_service.upsert_tickets(body.shop_id, fetched)
        else:
            stored = commerce_service.upsert_appeals(body.shop_id, fetched)
        run = commerce_service.record_sync(body.shop_id, resource, fetched=len(fetched), stored=stored, started_at=started_at)
        result = {"resource": resource, "shop_id": str(body.shop_id), "fetched": len(fetched), "stored": stored, "sync_run": run}
        if resource == "after_sales":
            try:
                prep = commerce_service.auto_prepare_eligible(str(body.shop_id))
                result["auto_prepared"] = prep.get("prepared", 0)
            except Exception:
                result["auto_prepared"] = 0
        return result
    except (CommerceAPIError, RuntimeError, ValueError) as exc:
        commerce_service.record_sync(body.shop_id, resource, fetched=len(fetched), stored=0, status="failed", error=str(exc), started_at=started_at)
        raise HTTPException(502, f"拼多多{resource}同步失败：{str(exc)[:300]}") from exc


def configured_obsidian_bridge() -> ObsidianBridge:
    obs = load_obsidian_config(config)
    if not obs.get("enabled") or not obs.get("vault_path"):
        raise HTTPException(409, "Obsidian 知识库尚未启用或配置")
    bridge = ObsidianBridge(
        vault_path=obs["vault_path"],
        db_manager=db_manager, root=obs.get("root", "PDD客服"),
    )
    bridge.setup()
    return bridge


def validate_http_endpoint(value: Any) -> str:
    """Validate service endpoints without ever accepting embedded credentials."""
    endpoint = str(value or "").strip().rstrip("/")
    parsed = urlparse(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("服务地址必须是有效的 http/https URL")
    if parsed.username or parsed.password:
        raise ValueError("服务地址不能包含用户名或密码")
    return endpoint


PRIVATE_ACCOUNT_FIELDS = frozenset({"password", "cookies", "credential_ref"})


def public_account_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return the single safe account schema shared by every management client."""
    public_row = {
        key: value for key, value in row.items()
        if key not in PRIVATE_ACCOUNT_FIELDS
    }
    readiness = runtime_manager.readiness(row)
    public_row["runtime_ready"] = readiness["ready"]
    public_row["runtime_blockers"] = readiness["issues"]
    return public_row


def load_public_pdd_account(channel_name: str, shop_id: str, user_id: str) -> Dict[str, Any]:
    """Reload a persisted account so Keychain/readiness fields cannot drift by endpoint."""
    account = db_manager.get_account(channel_name, shop_id, user_id)
    shop = db_manager.get_shop(channel_name, shop_id)
    if not account or not shop:
        raise RuntimeError("账号或店铺信息读取失败")
    return public_account_row({
        **account,
        "channel_name": channel_name,
        "shop_name": shop.get("shop_name") or shop_id,
        "shop_logo": shop.get("shop_logo"),
    })


def persist_pdd_account(result: Dict[str, Any]) -> Dict[str, Any]:
    channel_name = str(result.get("channel_name") or "pinduoduo")
    shop_id = str(result["shop_id"])
    user_id = str(result["user_id"])
    existing_shop = db_manager.get_shop(channel_name, shop_id)
    if existing_shop:
        db_manager.update_shop_info(
            channel_name, shop_id, shop_name=result.get("shop_name"),
            shop_logo=result.get("shop_logo"),
        )
    else:
        if not db_manager.add_shop(
            channel_name, shop_id, str(result.get("shop_name") or shop_id),
            result.get("shop_logo"), "由统一管理端登录自动添加",
        ):
            raise RuntimeError("店铺信息写入失败")
    account = db_manager.get_account(channel_name, shop_id, user_id)
    if account:
        ok = db_manager.update_account_info(
            channel_name, shop_id, user_id, username=str(result["username"]),
            password=str(result["password"]), cookies=result.get("cookies"), status=1,
        )
    else:
        ok = db_manager.add_account(
            channel_name, shop_id, user_id, str(result["username"]),
            str(result["password"]), result.get("cookies"),
        )
        if ok:
            db_manager.update_account_status(channel_name, shop_id, user_id, 1)
    if not ok:
        raise RuntimeError("账号信息写入失败")
    try:
        obs = load_obsidian_config(config)
        if obs.get("enabled") and obs.get("vault_path"):
            ObsidianBridge(
                vault_path=obs["vault_path"], db_manager=db_manager,
                root=obs.get("root", "PDD客服"),
            )._shop_folder(shop_id, str(result.get("shop_name") or ""))
    except Exception as exc:
        create_operational_alert(
            "obsidian",
            "Obsidian 店铺目录初始化失败",
            str(exc),
            shop_id=shop_id,
            severity="warning",
        )
    return load_public_pdd_account(channel_name, shop_id, user_id)


def audit(request: Request, user, action, resource_type, resource_id=None, shop_id=None, detail=None):
    admin_repository.add_audit(user, action, resource_type, resource_id, shop_id, detail, request.client.host if request.client else None)


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version, "initialized": admin_repository.has_users()}


@app.post("/api/bootstrap")
def bootstrap(body: BootstrapBody, request: Request):
    try:
        result = admin_repository.bootstrap_owner(body.username, body.password, body.display_name)
        admin_repository.add_audit(result, "bootstrap", "system", detail={"username": body.username}, ip_address=request.client.host if request.client else None)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request):
    result = admin_repository.authenticate(body.username, body.password, body.client_name)
    if not result:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    audit(request, result["user"], "login", "session", detail={"client": body.client_name})
    return result


@app.post("/api/auth/logout")
def logout(request: Request, token: str = Depends(bearer_token), user=Depends(current_user)):
    admin_repository.revoke_token(token)
    audit(request, user, "logout", "session")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    return {**user, "permissions": permissions_for(user["role"])}



def build_multi_shop_ops_policy(user: Dict[str, Any]) -> Dict[str, Any]:
    """Summarize multi-shop runtime scope and automation policy for ops surfaces.

    This is visibility only: start-all / diagnosis / dashboards already enforce
    shop scope via allowed_shops(); the UI needs a single readable contract.
    """
    allowed = allowed_shops(user)
    role = str(user.get("role") or "viewer")
    assigned = [str(x) for x in (user.get("shop_ids") or []) if str(x).strip()]
    scope_mode = "all" if allowed is None else "assigned"

    rows = db_manager.get_all_accounts_with_details() or []
    scoped_rows: list[Dict[str, Any]] = []
    for row in rows:
        sid = str(row.get("shop_id") or "")
        if allowed is not None and sid not in allowed:
            continue
        scoped_rows.append(row)

    all_shop_ids = sorted({str(row.get("shop_id") or "") for row in rows if row.get("shop_id") is not None})
    shop_ids = sorted({str(row.get("shop_id") or "") for row in scoped_rows if row.get("shop_id") is not None})
    runtime_items = runtime_manager.status(allowed)
    runtime_by_key = {
        f"{item.get('shop_id')}:{item.get('user_id')}": item
        for item in runtime_items
    }

    running_accounts = 0
    ready_accounts = 0
    blocked_accounts = 0
    error_accounts = 0
    for row in scoped_rows:
        key = f"{row.get('shop_id')}:{row.get('user_id')}"
        runtime = runtime_by_key.get(key) or {}
        state = str(runtime.get("state") or "stopped")
        if state == "running":
            running_accounts += 1
        elif state == "error":
            error_accounts += 1
        readiness = runtime_manager.readiness(row)
        if readiness.get("ready"):
            ready_accounts += 1
        else:
            blocked_accounts += 1

    if allowed is None:
        authorized_shop_count = len(all_shop_ids)
    else:
        authorized_shop_count = len(assigned)
    return {
        "role": role,
        "scope_mode": scope_mode,
        "assigned_shop_ids": None if allowed is None else sorted(assigned),
        "authorized_shop_count": authorized_shop_count,
        "total_shop_count": len(all_shop_ids),
        "visible_shop_count": len(shop_ids),
        "account_count": len(scoped_rows),
        "running_accounts": running_accounts,
        "ready_accounts": ready_accounts,
        "blocked_accounts": blocked_accounts,
        "error_accounts": error_accounts,
        "auto_start_all": bool(config.get("automation.auto_start_all", False)),
        "auto_diagnosis_enabled": bool(config.get("automation.auto_diagnosis_enabled", True)),
        "auto_diagnosis_time": config.get("automation.auto_diagnosis_time", "08:30"),
        "daily_report_enabled": bool(config.get("reports.enabled", True)),
        "daily_report_time": config.get("reports.daily_time", "09:00"),
        "feishu_notify_ready": bool(public_notification_settings(config).get("ready")),
        "policy": {
            "start_all_respects_shop_scope": True,
            "diagnosis_respects_shop_scope": True,
            "learning_proposal_only": True,
            "no_auto_platform_submit": True,
        },
        "notes": [
            "启动全部、诊断与看板仅作用于当前角色授权店铺",
            "owner/admin 可看全部店铺；其他角色仅授权店铺",
            "学习结果默认提案制，工作台不自动提交平台售后/工单",
            "飞书入口仅推送日报/告警摘要，不扩大平台写权限",
        ],
    }


@app.get("/api/system/status")
def system_status(user=Depends(require("dashboard.read"))):
    obs = load_obsidian_config(config)
    readiness = runtime_manager.readiness()
    backend = str(config.get("agent.backend", "builtin") or "builtin")
    if backend == "hermes":
        model_configured = bool(
            str(config.get("agent.hermes_endpoint", "") or "").strip()
            and str(config.get("agent.hermes_model", "") or "").strip()
        )
        effective_model = config.get("agent.hermes_model") or None
    else:
        model_configured = bool(
            str(config.get("llm.api_key", "") or "").strip()
            and str(config.get("llm.model_name", "") or "").strip()
        )
        effective_model = config.get("llm.model_name") or None
    latest_dsr_rows = operations_service.latest_dsr()
    dsr_last_captured = max(
        (row.get("captured_at") for row in latest_dsr_rows if row.get("captured_at")),
        default=None,
    )
    dsr_connected = bool(latest_dsr_rows)
    return {
        "llm_configured": model_configured,
        "llm_model": effective_model,
        "agent_backend": backend,
        "hermes_configured": bool(
            str(config.get("agent.hermes_endpoint", "") or "").strip()
            and str(config.get("agent.hermes_model", "") or "").strip()
        ),
        "obsidian_enabled": bool(obs.get("enabled")),
        "obsidian_configured": bool(obs.get("vault_path")),
        "auto_start_all": bool(config.get("automation.auto_start_all", False)),
        "auto_diagnosis_enabled": bool(config.get("automation.auto_diagnosis_enabled", True)),
        "auto_diagnosis_time": config.get("automation.auto_diagnosis_time", "08:30"),
        "daily_report_enabled": bool(config.get("reports.enabled", True)),
        "daily_report_time": config.get("reports.daily_time", "09:00"),
        "notifications": public_notification_settings(config),
        "dsr_source": "connected" if dsr_connected else "pending",
        "dsr_enabled": bool(config.get("dsr.enabled", True)),
        "dsr_sync_interval_hours": float(config.get("dsr.sync_interval_hours", 6) or 6),
        "dsr_last_captured_at": dsr_last_captured,
        "quality_completeness": operations_service.quality_completeness(rows=latest_dsr_rows),
        "data_sync": {
            "dsr": {
                "status": "connected" if dsr_connected else "never",
                "source": "connected" if dsr_connected else "pending",
                "last_captured_at": dsr_last_captured,
                "enabled": bool(config.get("dsr.enabled", True)),
                "interval_hours": float(config.get("dsr.sync_interval_hours", 6) or 6),
            },
            "commerce": commerce_service.latest_sync_overview(),
        },
        "runtime_ready": readiness["ready"],
        "runtime_blockers": readiness["issues"],
        "multi_shop": build_multi_shop_ops_policy(user),
    }


@app.get("/api/settings")
def settings(user=Depends(require("settings.manage"))):
    obs = load_obsidian_config(config)
    return {
        "llm": {
            "model_name": config.get("llm.model_name", ""),
            "api_base": config.get("llm.api_base", ""),
            "api_key_configured": bool(str(config.get("llm.api_key", "") or "").strip()),
        },
        "prompt": {
            "role_prompt": config.get("prompt.role_prompt", ""),
            "tone": config.get("prompt.tone", ""),
            "response_style": config.get("prompt.response_style", ""),
            "language_policy": config.get("prompt.language_policy", ""),
            "few_shot_examples": config.get("prompt.few_shot_examples", []) or [],
            "instructions": config.get("prompt.instructions", []) or [],
            "forbidden_topics": config.get("prompt.forbidden_topics", []) or [],
            "handoff_rules": config.get("prompt.handoff_rules", []) or [],
        },
        "agent": {
            "backend": config.get("agent.backend", "builtin"),
            "hermes_endpoint": config.get("agent.hermes_endpoint", "http://127.0.0.1:8642/v1"),
            "hermes_model": config.get("agent.hermes_model", "hermes-agent"),
            "hermes_api_key_configured": bool(
                str(config.get("agent.hermes_api_key", "") or "").strip()
            ),
            "ops_enhance": bool(config.get("agent.ops_enhance", False)),
        },
        "learning": {
            "enabled": bool(config.get("learning.enabled", True)),
            "proposal_only": True,
            "auto_publish": False,
        },
        "obsidian": {
            "enabled": bool(obs.get("enabled")),
            "vault_path": obs.get("vault_path", ""),
            "root": obs.get("root", "PDD客服"),
        },
        "automation": {
            "auto_start_all": bool(config.get("automation.auto_start_all", False)),
            "auto_diagnosis_enabled": bool(config.get("automation.auto_diagnosis_enabled", True)),
            "auto_diagnosis_time": config.get("automation.auto_diagnosis_time", "08:30"),
        },
        "reports": {
            "enabled": bool(config.get("reports.enabled", True)),
            "daily_time": config.get("reports.daily_time", "09:00"),
        },
        "notifications": public_notification_settings(config),
        "instant_reply": {
            "enabled": bool(config.get("instant_reply.enabled", True)),
            "message": str(config.get("instant_reply.message", "") or ""),
            "scope": str(config.get("instant_reply.scope", "new_session") or "new_session"),
            "session_gap_minutes": int(config.get("instant_reply.session_gap_minutes", 60) or 60),
        },
        "auto_triage": {
            "enabled": bool(config.get("auto_triage.enabled", True)),
            "refund_threshold_yuan": float(config.get("auto_triage.refund_threshold_yuan", 50.0) or 50.0),
            "after_sales_reasons": list(config.get("auto_triage.after_sales_reasons", []) or []),
            "ticket_types": list(config.get("auto_triage.ticket_types", []) or []),
        },
    }


class FeishuTestBody(BaseModel):
    webhook_url: Optional[str] = None
    secret: Optional[str] = None


@app.post("/api/notifications/feishu/test")
def test_feishu_notification(body: FeishuTestBody = FeishuTestBody(), user=Depends(require("settings.manage"))):
    """Send a one-off Feishu test message. Never returns webhook/secret values."""
    try:
        if body.webhook_url:
            validate_feishu_webhook_url(body.webhook_url)
        result = send_test_message(
            config,
            override_webhook=str(body.webhook_url or ""),
            override_secret=str(body.secret or ""),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not result.get("ok"):
        raise HTTPException(400, result.get("error") or "飞书测试通知失败")
    return {"ok": True, "message": "测试通知已发送"}


@app.patch("/api/settings")
def update_settings(body: SettingsPatch, request: Request, user=Depends(require("settings.manage"))):
    data = body.model_dump(exclude_unset=True)
    key_map = {
        "llm_model_name": "llm.model_name", "llm_api_base": "llm.api_base", "llm_api_key": "llm.api_key",
        "obsidian_enabled": "obsidian.enabled", "obsidian_vault_path": "obsidian.vault_path", "obsidian_root": "obsidian.root",
        "auto_start_all": "automation.auto_start_all",
        "auto_diagnosis_enabled": "automation.auto_diagnosis_enabled",
        "auto_diagnosis_time": "automation.auto_diagnosis_time",
        "daily_report_enabled": "reports.enabled", "daily_report_time": "reports.daily_time",
        "prompt_role_prompt": "prompt.role_prompt", "prompt_tone": "prompt.tone",
        "prompt_response_style": "prompt.response_style", "prompt_instructions": "prompt.instructions",
        "prompt_language_policy": "prompt.language_policy",
        "prompt_few_shot_examples": "prompt.few_shot_examples",
        "prompt_forbidden_topics": "prompt.forbidden_topics", "prompt_handoff_rules": "prompt.handoff_rules",
        "agent_backend": "agent.backend", "hermes_endpoint": "agent.hermes_endpoint",
        "hermes_api_key": "agent.hermes_api_key", "hermes_model": "agent.hermes_model",
        "learning_enabled": "learning.enabled", "learning_auto_publish": "learning.auto_publish",
        "ops_enhance": "agent.ops_enhance",
        "feishu_enabled": "notifications.feishu_enabled",
        "feishu_webhook_url": "notifications.feishu_webhook_url",
        "feishu_secret": "notifications.feishu_secret",
        "notify_daily_report": "notifications.notify_daily_report",
        "notify_alerts": "notifications.notify_alerts",
        "alert_min_severity": "notifications.alert_min_severity",
        "instant_reply_enabled": "instant_reply.enabled",
        "instant_reply_message": "instant_reply.message",
        "instant_reply_scope": "instant_reply.scope",
        "instant_reply_session_gap_minutes": "instant_reply.session_gap_minutes",
        "auto_triage_enabled": "auto_triage.enabled",
        "auto_triage_refund_threshold_yuan": "auto_triage.refund_threshold_yuan",
        "auto_triage_after_sales_reasons": "auto_triage.after_sales_reasons",
        "auto_triage_ticket_types": "auto_triage.ticket_types",
    }
    if "daily_report_time" in data:
        import re
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(data["daily_report_time"])):
            raise HTTPException(400, "日报时间格式必须为 HH:MM")
    if "auto_diagnosis_time" in data:
        import re
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(data["auto_diagnosis_time"])):
            raise HTTPException(400, "自动诊断时间格式必须为 HH:MM")
    target_obsidian_enabled = bool(data.get("obsidian_enabled", config.get("obsidian.enabled", True)))
    target_obsidian_path = str(data.get("obsidian_vault_path", config.get("obsidian.vault_path", ""))).strip()
    if target_obsidian_enabled and not target_obsidian_path:
        raise HTTPException(400, "启用 Obsidian 前必须配置 Vault 路径")
    if data.get("learning_auto_publish"):
        raise HTTPException(400, "自进化学习只能生成待审核建议，禁止自动发布")
    if "hermes_endpoint" in data:
        try:
            data["hermes_endpoint"] = validate_http_endpoint(data["hermes_endpoint"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if "feishu_webhook_url" in data:
        try:
            data["feishu_webhook_url"] = validate_feishu_webhook_url(data.get("feishu_webhook_url") or "")
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if "alert_min_severity" in data and data["alert_min_severity"] is not None:
        sev = str(data["alert_min_severity"] or "").strip().lower()
        if sev not in {"info", "warning", "error", "critical"}:
            raise HTTPException(400, "告警最低级别必须是 info/warning/error/critical")
        data["alert_min_severity"] = sev
    if "auto_triage_refund_threshold_yuan" in data and data["auto_triage_refund_threshold_yuan"] is not None:
        try:
            thr = float(data["auto_triage_refund_threshold_yuan"])
        except (TypeError, ValueError):
            raise HTTPException(400, "退款阈值必须是数字")
        if thr < 0 or thr > 100000:
            raise HTTPException(400, "退款阈值须在 0~100000 元之间")
        data["auto_triage_refund_threshold_yuan"] = thr
    for list_field in ("auto_triage_after_sales_reasons", "auto_triage_ticket_types"):
        if list_field in data and data[list_field] is not None:
            data[list_field] = [str(x).strip() for x in data[list_field] if str(x).strip()]
    for field, value in data.items():
        if field in {"llm_api_key", "hermes_api_key", "feishu_secret"} and not value:
            continue
        if field == "feishu_webhook_url" and value is None:
            continue
        config.set(key_map[field], value, save=False)
    config.save()
    if target_obsidian_enabled:
        configured_obsidian_bridge()
    audit(request, user, "update", "settings", detail={
        k: (
            "[REDACTED]"
            if k in {"llm_api_key", "hermes_api_key", "feishu_secret", "feishu_webhook_url"}
            else v
        )
        for k, v in data.items()
    })
    return settings(user)


def _agent_governance() -> AgentGovernanceService:
    return AgentGovernanceService(database_manager=db_manager, config_obj=config)


def _agent_actor(user: Dict[str, Any]) -> str:
    return str(user.get("username") or user.get("id") or "operator")



def _record_manual_reply_learning(
    *,
    row: dict,
    corrected_reply: str,
    actor: str,
    prior_status: str,
    prior_handler: str,
    prior_reply: str,
    prior_error: str,
    inbound: str,
) -> dict:
    """Session-center correction path: feedback always preferred; skill proposal when useful.

    Learning is proposal-only. Failures never block a successful buyer reply.
    """
    corrected = (corrected_reply or "").strip()
    if not corrected:
        return {}
    should_learn = (
        prior_status == "failed"
        or prior_handler in {"ai", "ai_unavailable"}
        or bool(prior_reply)
        or bool(prior_error)
    )
    if not should_learn:
        # Pure first-touch human reply with no prior AI output: skip noise.
        return {}
    try:
        from database.agent_governance_service import AgentGovernanceService

        governance = AgentGovernanceService()
        if not bool(getattr(governance, "config", None) and governance.config.get("learning.enabled", True)):
            # Still try; add_feedback itself enforces the flag.
            pass
        feedback = governance.add_feedback(
            {
                "shop_id": row.get("shop_id"),
                "message_record_id": row.get("id"),
                "feedback_type": "manual_correction" if (prior_reply or prior_status == "failed") else "manual_reply",
                "original_reply": prior_reply or None,
                "corrected_reply": corrected,
                "metadata": {
                    "source": "conversation_center",
                    "prior_status": prior_status,
                    "prior_handler": prior_handler,
                    "prior_error": prior_error[:500] if prior_error else "",
                    "buyer_question": inbound[:2000],
                    "buyer_uid": row.get("buyer_uid"),
                },
            },
            actor=actor,
        )
        result = {
            "feedback_id": feedback.get("id"),
            "proposal_id": None,
            "proposal_status": None,
        }
        # Local skill candidate when operator corrected a failed/AI reply.
        # Never auto-publish; create_proposal locks pending_review.
        if prior_status == "failed" or prior_handler in {"ai", "ai_unavailable"} or prior_reply:
            question = inbound or "（买家原问未记录）"
            original = prior_reply or "（无可用 AI 原回复）"
            title = f"会话纠正沉淀：{question[:40]}"
            proposed = (
                "# 人工纠正沉淀 Skill\n\n"
                "## 触发场景\n"
                f"- 买家问题：{question}\n"
                "- 来源：会话中心人工接管\n\n"
                "## 不推荐写法\n"
                f"{original}\n\n"
                "## 推荐写法\n"
                f"{corrected}\n\n"
                "## 约束\n"
                "- 不得编造物流时效、赔付、库存\n"
                "- 高风险售后仅生成草稿，人工确认后提交\n"
                "- 知识不足时说明需核实或转人工\n"
            )
            if prior_error:
                proposed += f"\n## 原失败原因（运营可见）\n{prior_error}\n"
            proposal = governance.create_proposal(
                {
                    "proposal_type": "skill",
                    "title": title[:255],
                    "rationale": (
                        "会话中心人工纠正自动生成的候选 Skill，仅供审核；"
                        "不会自动写入生产 Prompt/Skill。"
                    ),
                    "current_content": original[:100000],
                    "proposed_content": proposed[:100000],
                    "evidence": [
                        {
                            "kind": "manual_correction",
                            "source": "conversation_center",
                            "message_record_id": row.get("id"),
                            "shop_id": row.get("shop_id"),
                            "feedback_id": feedback.get("id"),
                            "prior_status": prior_status,
                            "prior_handler": prior_handler,
                        }
                    ],
                },
                actor=f"conversation:{actor}",
            )
            if proposal.get("status") == "pending_review":
                result["proposal_id"] = proposal.get("id")
                result["proposal_status"] = proposal.get("status")
            # Disabled shop SOP memory candidate; operator must enable for runtime.
            try:
                from database.memory_service import AgentMemoryService

                memory = AgentMemoryService().upsert_from_correction(
                    shop_id=row.get("shop_id"),
                    buyer_uid=row.get("buyer_uid"),
                    title=f"会话纠正SOP：{question[:40]}"[:255],
                    content=(
                        f"买家问题：{question}\n"
                        f"推荐回复：{corrected}\n"
                        f"不推荐：{original}"
                    )[:4000],
                    actor=f"conversation:{actor}",
                    memory_type="shop_sop" if row.get("shop_id") else "env_fact",
                    source="conversation_learning",
                    enabled=False,
                    metadata={
                        "message_record_id": row.get("id"),
                        "feedback_id": feedback.get("id"),
                    },
                )
                if memory:
                    result["memory_id"] = memory.get("id")
            except Exception:
                pass
        return result
    except Exception as exc:
        try:
            from utils.logger_loguru import get_logger
            get_logger("server").warning(
                "manual reply learning capture failed: %s", type(exc).__name__
            )
        except Exception:
            pass
        return {"error": "learning_capture_failed"}



def _record_workbench_confirm_learning(
    *,
    shop_id: str,
    resource_type: str,
    external_id: str,
    item: dict,
    actor: str,
) -> dict:
    """Workbench semi-auto confirm → feedback + pending_review skill proposal.

    Mirrors conversation-center learning. Never blocks confirm success; proposal_only.
    """
    draft = str((item or {}).get("draft_text") or "").strip()
    if not draft:
        return {}
    suggestion = (item or {}).get("ai_suggestion") if isinstance((item or {}).get("ai_suggestion"), dict) else {}
    ai_draft = str(
        (suggestion or {}).get("draft_text")
        or (suggestion or {}).get("next_action")
        or ""
    ).strip()
    title_hint = str((item or {}).get("title") or external_id or resource_type)[:40]
    try:
        from database.agent_governance_service import AgentGovernanceService
        from database.memory_service import AgentMemoryService

        governance = AgentGovernanceService()
        feedback = governance.add_feedback(
            {
                "shop_id": shop_id,
                "feedback_type": "workbench_confirm",
                "original_reply": ai_draft or None,
                "corrected_reply": draft,
                "metadata": {
                    "source": "workbench",
                    "resource_type": resource_type,
                    "external_id": external_id,
                    "collaboration_tier": (item or {}).get("collaboration_tier")
                    or (suggestion or {}).get("collaboration_tier"),
                    "category": (suggestion or {}).get("category"),
                    "workflow_status": (item or {}).get("workflow_status"),
                },
            },
            actor=actor,
        )
        result = {
            "feedback_id": feedback.get("id"),
            "proposal_id": None,
            "proposal_status": None,
            "memory_id": None,
        }
        title_line = (item or {}).get("title") or ""
        proposed = "\n".join([
            "# 工作台半自动确认沉淀 Skill",
            "",
            "## 资源",
            f"- 类型：{resource_type}",
            f"- 外部ID：{external_id}",
            f"- 标题：{title_line}",
            "",
            "## AI 建议摘录",
            ai_draft or "（无 AI 草稿）",
            "",
            "## 人工确认后的处理草稿",
            draft,
            "",
            "## 约束",
            "- 仅生成内部草稿与建议，禁止自动提交平台售后/工单/申诉",
            "- 高风险事项必须人工拍板",
            "- 不得编造证据、时效与赔付承诺",
            "",
        ])
        proposal = governance.create_proposal(
            {
                "proposal_type": "skill",
                "title": f"工作台确认沉淀：{title_hint}"[:255],
                "rationale": (
                    "售后工作台半自动确认后自动生成的候选 Skill，仅供审核；"
                    "不会自动写入生产 Prompt/Skill，也不会提交平台。"
                ),
                "current_content": (ai_draft or "")[:100000] or None,
                "proposed_content": proposed[:100000],
                "evidence": [
                    {
                        "kind": "workbench_confirm",
                        "source": "workbench",
                        "shop_id": shop_id,
                        "resource_type": resource_type,
                        "external_id": external_id,
                        "feedback_id": feedback.get("id"),
                        "collaboration_tier": (item or {}).get("collaboration_tier"),
                    }
                ],
            },
            actor=f"workbench:{actor}",
        )
        if proposal.get("status") == "pending_review":
            result["proposal_id"] = proposal.get("id")
            result["proposal_status"] = proposal.get("status")

        memory = AgentMemoryService().upsert_from_correction(
            shop_id=shop_id,
            buyer_uid=None,
            title=f"工作台SOP：{resource_type}:{title_hint}"[:255],
            content="\n".join([
                f"资源类型 {resource_type} / {external_id}",
                "确认草稿：",
                draft[:1500],
            ]),
            actor=f"workbench:{actor}",
            memory_type="shop_sop",
            source="workbench_learning",
            enabled=False,
            metadata={
                "resource_type": resource_type,
                "external_id": external_id,
                "feedback_id": feedback.get("id"),
            },
        )
        if memory:
            result["memory_id"] = memory.get("id")
        return result
    except Exception as exc:
        try:
            from utils.logger_loguru import get_logger
            get_logger("server").warning(
                "workbench confirm learning capture failed: %s", type(exc).__name__
            )
        except Exception:
            pass
        return {"error": "learning_capture_failed"}


def _record_workbench_result_learning(
    *,
    shop_id: str,
    resource_type: str,
    external_id: str,
    item: dict,
    workflow_status: str,
    result_note: str | None,
    actor: str,
) -> dict:
    """Workbench official-result backfill → feedback + pending_review skill proposal.

    Closes the semi-auto loop after human platform submission. proposal_only only;
    never blocks result save; never mutates platform or auto_publishes.
    """
    draft = str((item or {}).get("draft_text") or "").strip()
    note = str(result_note or (item or {}).get("result_note") or "").strip()
    status = str(workflow_status or (item or {}).get("workflow_status") or "").strip()
    if not draft and not note:
        return {}
    suggestion = (item or {}).get("ai_suggestion") if isinstance((item or {}).get("ai_suggestion"), dict) else {}
    ai_draft = str(
        (suggestion or {}).get("draft_text")
        or (suggestion or {}).get("next_action")
        or ""
    ).strip()
    title_hint = str((item or {}).get("title") or external_id or resource_type)[:40]
    try:
        from database.agent_governance_service import AgentGovernanceService
        from database.memory_service import AgentMemoryService

        governance = AgentGovernanceService()
        feedback = governance.add_feedback(
            {
                "shop_id": shop_id,
                "feedback_type": "workbench_result",
                "original_reply": ai_draft or draft or None,
                "corrected_reply": note or draft or status,
                "metadata": {
                    "source": "workbench",
                    "resource_type": resource_type,
                    "external_id": external_id,
                    "collaboration_tier": (item or {}).get("collaboration_tier")
                    or (suggestion or {}).get("collaboration_tier"),
                    "category": (suggestion or {}).get("category"),
                    "workflow_status": status,
                    "mode": "official_result_backfill",
                },
            },
            actor=actor,
        )
        result = {
            "feedback_id": feedback.get("id"),
            "proposal_id": None,
            "proposal_status": None,
            "memory_id": None,
        }
        title_line = (item or {}).get("title") or ""
        proposed = "\n".join([
            "# 工作台官方结果回填沉淀 Skill",
            "",
            "## 资源",
            f"- 类型：{resource_type}",
            f"- 外部ID：{external_id}",
            f"- 标题：{title_line}",
            f"- 系统内结果阶段：{status or '（未标注）'}",
            "",
            "## AI 建议摘录",
            ai_draft or "（无 AI 草稿）",
            "",
            "## 确认/处理草稿",
            draft or "（无草稿）",
            "",
            "## 官方结果备注",
            note or "（无备注）",
            "",
            "## 约束",
            "- 仅生成内部草稿与建议，禁止自动提交平台售后/工单/申诉",
            "- 结果回填只更新本系统状态，平台真值以官方后台为准",
            "- 高风险事项必须人工拍板",
            "- 不得编造证据、时效与赔付承诺",
            "",
        ])
        proposal = governance.create_proposal(
            {
                "proposal_type": "skill",
                "title": f"工作台结果回填沉淀：{title_hint}"[:255],
                "rationale": (
                    "售后工作台官方结果回填后自动生成的候选 Skill，仅供审核；"
                    "不会自动写入生产 Prompt/Skill，也不会提交平台。"
                ),
                "current_content": (ai_draft or draft or "")[:100000] or None,
                "proposed_content": proposed[:100000],
                "evidence": [
                    {
                        "kind": "workbench_result",
                        "source": "workbench",
                        "shop_id": shop_id,
                        "resource_type": resource_type,
                        "external_id": external_id,
                        "feedback_id": feedback.get("id"),
                        "workflow_status": status,
                        "collaboration_tier": (item or {}).get("collaboration_tier"),
                    }
                ],
            },
            actor=f"workbench:{actor}",
        )
        if proposal.get("status") == "pending_review":
            result["proposal_id"] = proposal.get("id")
            result["proposal_status"] = proposal.get("status")

        memory = AgentMemoryService().upsert_from_correction(
            shop_id=shop_id,
            buyer_uid=None,
            title=f"工作台结果SOP：{resource_type}:{title_hint}"[:255],
            content="\n".join([
                f"资源类型 {resource_type} / {external_id}",
                f"结果阶段：{status or '（未标注）'}",
                "处理草稿：",
                (draft or "（无）")[:800],
                "官方结果备注：",
                (note or "（无）")[:800],
            ]),
            actor=f"workbench:{actor}",
            memory_type="shop_sop",
            source="workbench_result_learning",
            enabled=False,
            metadata={
                "resource_type": resource_type,
                "external_id": external_id,
                "workflow_status": status,
                "feedback_id": feedback.get("id"),
            },
        )
        if memory:
            result["memory_id"] = memory.get("id")
        return result
    except Exception as exc:
        try:
            from utils.logger_loguru import get_logger
            get_logger("server").warning(
                "workbench result learning capture failed: %s", type(exc).__name__
            )
        except Exception:
            pass
        return {"error": "learning_capture_failed"}




@app.get("/api/agent/capability-hub")
def agent_capability_hub(
    shop_id: Optional[str] = None,
    user=Depends(require("settings.manage")),
):
    """Agent capability / evolution hub snapshot (persona + pipeline + safety).

    Read-only operator view for Goal 5: Hermes/Agent as execution & evolution
    center, not a model relay. Never mutates production or auto-publishes.
    """
    from database.agent_context import build_agent_capability_hub
    from database.memory_service import AgentMemoryService

    governance = _agent_governance()
    memory = AgentMemoryService(database_manager=db_manager)
    return build_agent_capability_hub(
        shop_id=shop_id,
        config_obj=config,
        governance_service=governance,
        memory_service=memory,
    )

@app.get("/api/agent/config")
def agent_config(user=Depends(require("settings.manage"))):
    runtime = _agent_governance().runtime_context()
    return {
        "backend": config.get("agent.backend", "builtin"),
        "hermes": {
            "endpoint": config.get("agent.hermes_endpoint", "http://127.0.0.1:8642/v1"),
            "model": config.get("agent.hermes_model", "hermes-agent"),
            "api_key_configured": bool(str(config.get("agent.hermes_api_key", "") or "").strip()),
            "ops_enhance": bool(config.get("agent.ops_enhance", False)),
        },
        "prompt": runtime.get("prompt"),
        "skills": runtime.get("skills", []),
        "learning": {
            "enabled": bool(config.get("learning.enabled", True)),
            "proposal_only": True,
            "auto_publish": False,
        },
        "safety": {
            "production_mutation_requires_review": True,
            "knowledge_auto_publish": False,
        },
    }


@app.patch("/api/agent/config")
def update_agent_config(
    body: AgentConfigPatch,
    request: Request,
    user=Depends(require("settings.manage")),
):
    data = body.model_dump(exclude_unset=True)
    if data.get("auto_publish"):
        raise HTTPException(400, "禁止自动发布 Prompt、Skill 或生产知识")
    mapping = {
        "backend": "agent.backend",
        "hermes_endpoint": "agent.hermes_endpoint",
        "hermes_api_key": "agent.hermes_api_key",
        "hermes_model": "agent.hermes_model",
        "learning_enabled": "learning.enabled",
        "auto_publish": "learning.auto_publish",
        "ops_enhance": "agent.ops_enhance",
    }
    if "hermes_endpoint" in data:
        try:
            data["hermes_endpoint"] = validate_http_endpoint(data["hermes_endpoint"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    for field, value in data.items():
        if field == "hermes_api_key" and not value:
            continue
        config.set(mapping[field], value, save=False)
    config.set("learning.proposal_only", True, save=False)
    config.set("learning.auto_publish", False, save=False)
    config.save()
    audit(request, user, "update", "agent_config", detail={
        key: ("[REDACTED]" if key == "hermes_api_key" else value)
        for key, value in data.items()
    })
    return agent_config(user)


@app.get("/api/agent/prompts")
def agent_prompts(user=Depends(require("settings.manage"))):
    return {"items": _agent_governance().list_prompt_profiles()}


@app.post("/api/agent/prompts")
def create_agent_prompt(
    body: PromptProfileBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    data = body.model_dump(exclude_unset=True)
    if not str(data.get("name") or "").strip():
        raise HTTPException(400, "Prompt 名称不能为空")
    try:
        result = _agent_governance().save_prompt_profile(data, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "agent_prompt", str(result["id"]), detail={"name": result["name"]})
    return result


@app.patch("/api/agent/prompts/{profile_id}")
def update_agent_prompt(
    profile_id: int,
    body: PromptProfileBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    try:
        result = _agent_governance().save_prompt_profile(
            body.model_dump(exclude_unset=True), actor=_agent_actor(user), profile_id=profile_id
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "update", "agent_prompt", str(profile_id), detail={"version": result["version"]})
    return result


@app.get("/api/agent/skills")
def agent_skills(user=Depends(require("settings.manage"))):
    return {"items": _agent_governance().list_skills()}


@app.post("/api/agent/skills")
def create_agent_skill(
    body: SkillBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    data = body.model_dump(exclude_unset=True)
    if not str(data.get("name") or "").strip() or not str(data.get("content") or "").strip():
        raise HTTPException(400, "Skill 名称和内容不能为空")
    try:
        result = _agent_governance().save_skill(data, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "agent_skill", str(result["id"]), detail={"name": result["name"]})
    return result


@app.patch("/api/agent/skills/{skill_id}")
def update_agent_skill(
    skill_id: int,
    body: SkillBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    try:
        result = _agent_governance().save_skill(
            body.model_dump(exclude_unset=True), actor=_agent_actor(user), skill_id=skill_id
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "update", "agent_skill", str(skill_id), detail={"version": result["version"]})
    return result


@app.post("/api/agent/skills/{skill_id}/enable")
def enable_agent_skill(skill_id: int, request: Request, user=Depends(require("settings.manage"))):
    try:
        result = _agent_governance().set_skill_enabled(skill_id, True, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    audit(request, user, "enable", "agent_skill", str(skill_id))
    return result


@app.post("/api/agent/skills/{skill_id}/disable")
def disable_agent_skill(skill_id: int, request: Request, user=Depends(require("settings.manage"))):
    try:
        result = _agent_governance().set_skill_enabled(skill_id, False, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    audit(request, user, "disable", "agent_skill", str(skill_id))
    return result



@app.get("/api/agent/memories")
def list_agent_memories(
    shop_id: Optional[str] = None,
    buyer_uid: Optional[str] = None,
    memory_type: Optional[str] = None,
    enabled_only: bool = False,
    limit: int = 100,
    user=Depends(require("settings.manage")),
):
    """List layered agent memories (shop SOP / buyer / env)."""
    from database.memory_service import AgentMemoryService

    service = AgentMemoryService(database_manager=db_manager)
    items = service.list_memories(
        shop_id=shop_id,
        buyer_uid=buyer_uid,
        memory_type=memory_type,
        enabled_only=enabled_only,
        limit=limit,
    )
    return {"items": items, "count": len(items)}


@app.post("/api/agent/memories")
def create_agent_memory(
    body: dict,
    request: Request,
    user=Depends(require("settings.manage")),
):
    """Curated memory write path (operator). Learning candidates stay disabled until enabled."""
    from database.memory_service import AgentMemoryService

    service = AgentMemoryService(database_manager=db_manager)
    try:
        result = service.save_memory(body or {}, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "agent_memory", str(result.get("id")), detail={"type": result.get("memory_type")})
    return result


@app.post("/api/agent/memories/{memory_id}/enable")
def enable_agent_memory(memory_id: int, request: Request, user=Depends(require("settings.manage"))):
    from database.memory_service import AgentMemoryService

    try:
        result = AgentMemoryService(database_manager=db_manager).set_enabled(memory_id, True, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "enable", "agent_memory", str(memory_id))
    return result


@app.post("/api/agent/memories/{memory_id}/disable")
def disable_agent_memory(memory_id: int, request: Request, user=Depends(require("settings.manage"))):
    from database.memory_service import AgentMemoryService

    try:
        result = AgentMemoryService(database_manager=db_manager).set_enabled(memory_id, False, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "disable", "agent_memory", str(memory_id))
    return result


@app.get("/api/agent/learning/proposals")
def learning_proposals(status_filter: Optional[str] = None, user=Depends(require("settings.manage"))):
    return {"items": _agent_governance().list_proposals(status_filter)}


@app.post("/api/agent/learning/proposals")
def create_learning_proposal(
    body: LearningProposalBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    try:
        result = _agent_governance().create_proposal(
            body.model_dump(), actor=_agent_actor(user)
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "learning_proposal", str(result["id"]), detail={"type": result["proposal_type"]})
    return result


def _review_learning_proposal(
    proposal_id: int,
    *,
    approve: bool,
    note: str,
    request: Request,
    user: Dict[str, Any],
):
    try:
        result = _agent_governance().review_proposal(
            proposal_id, approve=approve, actor=_agent_actor(user), note=note
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "approve" if approve else "reject", "learning_proposal", str(proposal_id))
    return result


@app.post("/api/agent/learning/proposals/{proposal_id}/approve")
def approve_learning_proposal(
    proposal_id: int,
    body: LearningReviewBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    return _review_learning_proposal(
        proposal_id, approve=True, note=body.note, request=request, user=user
    )


@app.post("/api/agent/learning/proposals/{proposal_id}/reject")
def reject_learning_proposal(
    proposal_id: int,
    body: LearningReviewBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    return _review_learning_proposal(
        proposal_id, approve=False, note=body.note, request=request, user=user
    )


@app.post("/api/agent/learning/proposals/{proposal_id}/publish")
def publish_learning_proposal(
    proposal_id: int,
    request: Request,
    user=Depends(require("settings.manage")),
):
    try:
        result = _agent_governance().publish_proposal(proposal_id, actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "publish", "learning_proposal", str(proposal_id))
    return result


@app.get("/api/agent/feedback")
def list_agent_feedback(
    shop_id: Optional[str] = None,
    limit: int = 100,
    user=Depends(require("settings.manage")),
):
    if shop_id:
        allowed_shops(user, shop_id)
    return {"items": _agent_governance().list_feedback(limit=limit, shop_id=shop_id)}


@app.post("/api/agent/feedback")
def add_agent_feedback(
    body: AgentFeedbackBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    if body.shop_id:
        allowed_shops(user, body.shop_id)
    try:
        result = _agent_governance().add_feedback(body.model_dump(), actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "agent_feedback", str(result["id"]), body.shop_id)
    return result


@app.post("/api/agent/learning/proposals/generate")
def generate_learning_proposal(
    body: HermesProposalGenerateBody,
    request: Request,
    user=Depends(require("settings.manage")),
):
    if body.shop_id:
        allowed_shops(user, body.shop_id)
    try:
        endpoint = validate_http_endpoint(
            str(config.get("agent.hermes_endpoint", "http://127.0.0.1:8642/v1") or "")
        )
        generator = HermesLearningClient(
            endpoint=endpoint,
            model=str(config.get("agent.hermes_model", "hermes-agent") or "hermes-agent"),
            api_key=str(config.get("agent.hermes_api_key", "") or ""),
        )
        result = _agent_governance().generate_proposal_from_feedback(
            body.model_dump(), actor=_agent_actor(user), generator=generator
        )
    except (ValueError, HermesProposalError) as exc:
        raise HTTPException(400, str(exc))
    audit(
        request, user, "generate", "learning_proposal", str(result["id"]), body.shop_id,
        detail={
            "proposal_type": body.proposal_type,
            "feedback_count": len(body.feedback_ids) if body.feedback_ids else body.limit,
            "source": "hermes",
            "status": "pending_review",
        },
    )
    return result


@app.post("/api/agent/hermes/health")
def hermes_health(
    body: Optional[HermesHealthBody] = None,
    user=Depends(require("settings.manage")),
):
    body = body or HermesHealthBody()
    try:
        endpoint = validate_http_endpoint(
            body.endpoint or config.get("agent.hermes_endpoint", "http://127.0.0.1:8642/v1")
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    api_key = body.api_key if body.api_key is not None else str(config.get("agent.hermes_api_key", "") or "")
    model = str(body.model or config.get("agent.hermes_model", "hermes-agent") or "hermes-agent")
    parsed = urlparse(endpoint)
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        root_path = path[:-3].rstrip("/")
        health_url = urlunparse(parsed._replace(path=f"{root_path}/health" or "/health", query="", fragment=""))
        models_url = f"{endpoint}/models"
    else:
        health_url = f"{endpoint}/health"
        models_url = f"{endpoint}/v1/models"
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    last_error = "Hermes 服务不可达"
    for check_url in (health_url, models_url):
        try:
            request = URLRequest(check_url, headers=headers, method="GET")
            with urlopen(request, timeout=3.0) as response:
                payload = json.loads(response.read(65536).decode("utf-8") or "{}")
                return {
                    "ok": 200 <= int(getattr(response, "status", 200)) < 300,
                    "endpoint": endpoint,
                    "model": model,
                    "api_key_configured": bool(api_key.strip()),
                    "checked": "health" if check_url == health_url else "models",
                    "service_status": payload.get("status") if isinstance(payload, dict) else None,
                }
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
            last_error = f"{type(exc).__name__}: Hermes 服务未通过健康检查"
    return {
        "ok": False,
        "endpoint": endpoint,
        "model": model,
        "api_key_configured": bool(api_key.strip()),
        "error": last_error,
    }


@app.get("/api/knowledge")
def knowledge(
    shop_id: str,
    knowledge_type: str = "cs",
    include_disabled: bool = True,
    scope: Optional[str] = None,
    user=Depends(require("knowledge.read")),
):
    allowed_shops(user, shop_id)
    resolve_db_shop_id(shop_id)
    service = KnowledgeService(config_obj=config, database_manager=db_manager)
    try:
        items = service.list_knowledge_items(
            shop_id, knowledge_type, include_disabled=include_disabled, scope=scope
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    sources = sorted({source for item in items for source in item.get("sources", [])})
    storage = service.storage_status()
    return {
        "source": "obsidian" if storage["obsidian_available"] else "management_degraded",
        "sources": sources,
        "view_mode": "management",
        "knowledge_type": knowledge_type,
        "storage_status": storage,
        "primary": storage["primary"],
        "runtime_source": storage["runtime_source"],
        "runtime_degraded": storage["runtime_degraded"],
        "sqlite_runtime_allowed": storage["sqlite_runtime_allowed"],
        "obsidian_available": storage["obsidian_available"],
        "fallback": storage["fallback"],
        "fallback_reason": storage["fallback_reason"],
        "items": items,
    }


@app.post("/api/knowledge")
def create_knowledge(body: KnowledgeBody, request: Request, user=Depends(require("knowledge.write"))):
    allowed_shops(user, body.shop_id)
    resolve_db_shop_id(body.shop_id)
    service = KnowledgeService(config_obj=config, database_manager=db_manager)
    payload = body.model_dump(exclude={"knowledge_type", "shop_id"})
    try:
        row = service.create_knowledge_item(
            knowledge_type=body.knowledge_type, shop_id=body.shop_id, **payload
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(
        request, user, "create", "knowledge", row["id"], body.shop_id,
        {"title": body.title, "knowledge_type": body.knowledge_type, "source": row.get("source")},
    )
    return row


@app.patch("/api/knowledge/{knowledge_id}")
def update_knowledge(
    knowledge_id: str,
    body: KnowledgePatch,
    shop_id: str,
    request: Request,
    knowledge_type: str = "cs",
    user=Depends(require("knowledge.write")),
):
    allowed_shops(user, shop_id)
    service = KnowledgeService(config_obj=config, database_manager=db_manager)
    visible = service.list_knowledge_items(shop_id, knowledge_type, include_disabled=True)
    if not any(item["id"] == knowledge_id or item.get("obsidian_id") == knowledge_id for item in visible):
        raise HTTPException(404, "知识不存在")
    try:
        row = service.update_knowledge_item(
            knowledge_id, knowledge_type=knowledge_type, shop_id=shop_id,
            **body.model_dump(exclude_unset=True),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not row:
        raise HTTPException(404, "知识不存在")
    audit(request, user, "update", "knowledge", knowledge_id, shop_id, {
        "knowledge_type": knowledge_type, **body.model_dump(exclude_unset=True)
    })
    return row


@app.delete("/api/knowledge/{knowledge_id}")
def delete_knowledge(
    knowledge_id: str,
    shop_id: str,
    request: Request,
    knowledge_type: str = "cs",
    user=Depends(require("knowledge.write")),
):
    allowed_shops(user, shop_id)
    service = KnowledgeService(config_obj=config, database_manager=db_manager)
    visible = service.list_knowledge_items(shop_id, knowledge_type, include_disabled=True)
    if not any(item["id"] == knowledge_id or item.get("obsidian_id") == knowledge_id for item in visible):
        raise HTTPException(404, "知识不存在")
    try:
        deleted = service.delete_knowledge_item(
            knowledge_id, knowledge_type=knowledge_type, shop_id=shop_id
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not deleted:
        raise HTTPException(404, "知识不存在")
    audit(request, user, "delete", "knowledge", knowledge_id, shop_id, {
        "knowledge_type": knowledge_type
    })
    return {"ok": True}


@app.post("/api/knowledge/ingest/upload")
async def ingest_knowledge_upload(
    request: Request,
    shop_id: str = Form(...),
    instructions: str = Form(""),
    files: List[UploadFile] = File(...),
    user=Depends(require("knowledge.write")),
):
    """Upload corpus files and create pending_review knowledge proposals."""
    allowed_shops(user, shop_id)
    resolve_db_shop_id(shop_id)
    if not files:
        raise HTTPException(400, "请至少上传一个语料文件")
    payloads = []
    for upload in files:
        raw = await upload.read()
        payloads.append(
            {
                "filename": upload.filename or "upload.bin",
                "content_type": upload.content_type or "",
                "content": raw,
            }
        )
    service = KnowledgeIngestService(config_obj=config)
    job = service.ingest_files(
        shop_id=shop_id,
        files=payloads,
        actor=_agent_actor(user),
        instructions=instructions or "",
    )
    audit(
        request, user, "ingest", "knowledge_corpus", job.get("id"), shop_id,
        {
            "source_kind": "upload",
            "status": job.get("status"),
            "proposal_ids": job.get("proposal_ids") or [],
            "file_count": len(payloads),
        },
    )
    if job.get("status") == "failed":
        # Still return job payload so clients can show details; use 400 for hard input/LLM config errors.
        raise HTTPException(400, job.get("error") or job.get("message") or "语料导入失败")
    return job


@app.post("/api/knowledge/ingest/url")
def ingest_knowledge_url(
    body: KnowledgeIngestUrlBody,
    request: Request,
    user=Depends(require("knowledge.write")),
):
    """Fetch a public URL and create pending_review knowledge proposals."""
    allowed_shops(user, body.shop_id)
    resolve_db_shop_id(body.shop_id)
    service = KnowledgeIngestService(config_obj=config)
    job = service.ingest_url(
        shop_id=body.shop_id,
        url=body.url,
        actor=_agent_actor(user),
        instructions=body.instructions or "",
    )
    audit(
        request, user, "ingest", "knowledge_corpus", job.get("id"), body.shop_id,
        {
            "source_kind": "url",
            "status": job.get("status"),
            "proposal_ids": job.get("proposal_ids") or [],
            "url": body.url,
        },
    )
    if job.get("status") == "failed":
        raise HTTPException(400, job.get("error") or job.get("message") or "链接导入失败")
    return job


@app.get("/api/knowledge/ingest/{job_id}")
def get_knowledge_ingest_job(job_id: str, user=Depends(require("knowledge.write"))):
    service = KnowledgeIngestService(config_obj=config)
    job = service.get_job(job_id)
    if not job:
        raise HTTPException(404, "导入任务不存在")
    allowed_shops(user, str(job.get("shop_id") or ""))
    return job


@app.post("/api/knowledge/scan")
@app.post("/api/knowledge/import-obsidian", deprecated=True)
def scan_obsidian(request: Request, user=Depends(require("knowledge.write"))):
    bridge = configured_obsidian_bridge()
    notes = bridge.list_notes()
    result = {"source": "obsidian", "notes": len(notes), "root": str(bridge.base_path)}
    audit(request, user, "rescan", "obsidian_knowledge", detail=result)
    return result


@app.post("/api/knowledge/products/sync")
async def sync_product_knowledge(
    body: ProductKnowledgeSyncBody,
    request: Request,
    user=Depends(require("knowledge.write")),
):
    """Synchronize product knowledge without exposing PDD credentials to clients."""
    allowed_shops(user, body.shop_id)
    shop_db_id = resolve_db_shop_id(body.shop_id)
    account = commerce_account_for_shop(body.shop_id)
    if _product_knowledge_sync_lock.locked():
        raise HTTPException(409, "已有产品知识同步任务正在运行，请稍后重试")

    knowledge_service = KnowledgeService(config_obj=config, database_manager=db_manager)
    product_sync = ProductSyncService(knowledge_service=knowledge_service)
    try:
        pdd_shop_id = int(body.shop_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "拼多多店铺 ID 格式不正确") from exc

    try:
        async with _product_knowledge_sync_lock:
            progress = await asyncio.to_thread(
                lambda: asyncio.run(product_sync.sync_shop(
                    shop_id=pdd_shop_id,
                    shop_db_id=shop_db_id,
                    user_id=str(account["user_id"]),
                    is_full_sync=body.full_sync,
                ))
            )
    except Exception as exc:
        create_operational_alert(
            "product_sync",
            "产品知识同步失败",
            f"{type(exc).__name__}: 请检查拼多多登录态、Obsidian 和 LLM 配置",
            shop_id=body.shop_id,
            severity="error",
        )
        audit(
            request, user, "sync_failed", "product_knowledge", shop_id=body.shop_id,
            detail={"full_sync": body.full_sync, "error_type": type(exc).__name__},
        )
        raise HTTPException(502, f"产品知识同步失败：{type(exc).__name__}") from exc

    result = {
        "shop_id": body.shop_id,
        "total": int(progress.total),
        "current": int(progress.current),
        "success": int(progress.success),
        "failed": int(progress.failed),
        "cancelled": bool(progress.cancelled),
        "phase": str(progress.phase),
        "platform_total": int(getattr(progress, "platform_total", progress.total)),
        "fetched": int(getattr(progress, "fetched", progress.current)),
        "scheduled": int(getattr(progress, "scheduled", progress.total)),
        "skipped": int(getattr(progress, "skipped", 0)),
        "invalid_items": int(getattr(progress, "invalid_items", 0)),
    }
    audit(
        request, user, "sync", "product_knowledge", shop_id=body.shop_id,
        detail={
            key: result[key]
            for key in (
                "platform_total", "fetched", "scheduled", "skipped",
                "invalid_items", "success", "failed", "cancelled", "phase",
            )
        },
    )
    return result


@app.post("/api/knowledge/sync-sqlite-to-obsidian")
@app.post("/api/knowledge/migrate-sqlite", deprecated=True)
def sync_sqlite_knowledge(request: Request, user=Depends(require("settings.manage"))):
    """Non-destructively mirror SQLite knowledge; the legacy route remains compatible."""
    bridge = configured_obsidian_bridge()
    legacy_reader = LegacySQLiteKnowledgeReader(db_manager)
    totals = {
        "exported": 0,
        "platform": 0,
        "customer_service": 0,
        "products": 0,
        "skipped": 0,
        "errors": 0,
        "shops": 0,
        "mode": "non_destructive_sync",
        "sqlite_preserved": True,
    }
    for shop in db_manager.get_shops_by_channel("pinduoduo"):
        result = bridge.migrate_legacy_sqlite_shop(
            legacy_reader=legacy_reader,
            shop_raw_id=str(shop["shop_id"]),
            shop_name=shop.get("shop_name") or "",
        )
        for key in ("exported", "platform", "customer_service", "products", "skipped", "errors"):
            totals[key] += int(result.get(key, 0))
        totals["shops"] += 1
    audit(request, user, "sync", "sqlite_to_obsidian_knowledge", detail=totals)
    return totals


@app.get("/api/dashboard")
def dashboard(days: int = 7, shop_id: str = "all", user=Depends(require("dashboard.read"))):
    allowed = allowed_shops(user, shop_id)
    if allowed is None:
        scoped_shop = None if shop_id == "all" else shop_id
        dsr_rows = operations_service.latest_dsr(scoped_shop)
        payload = {
            "summary": operations_service.summary(days, scoped_shop),
            "trend": operations_service.trend(days, scoped_shop),
            "shops": operations_service.per_shop(days),
            "dsr": dsr_rows,
            "alerts": operations_service.unresolved_alerts(10),
            "commerce": commerce_service.summary(shop_id=scoped_shop),
            "data_sync": {
                "dsr": {
                    "status": "connected" if dsr_rows else "never",
                    "source": "connected" if dsr_rows else "pending",
                    "last_captured_at": max(
                        (row.get("captured_at") for row in dsr_rows if row.get("captured_at")),
                        default=None,
                    ),
                },
                "commerce": commerce_service.latest_sync_overview(shop_id=scoped_shop),
                "quality_completeness": operations_service.quality_completeness(scoped_shop, rows=dsr_rows),
            },
            "diagnosis": diagnosis_service.latest_diagnosis(shop_id=shop_id),
            "actions": diagnosis_service.list_action_items(
                shop_id=scoped_shop,
                status="open",
                limit=20,
            ),
            "collaboration_model": {
                "auto": "低风险重复动作可自动执行并审计",
                "semi_auto": "AI 起草，人工一键确认后执行",
                "human_ai": "高风险仅建议，人工决策负责",
            },
        }
        return payload
    # 聚合授权店铺：所有 KPI、趋势、DSR 与告警都必须使用同一店铺范围。
    scoped_shop = None if shop_id == "all" else shop_id
    dsr_rows = [x for x in operations_service.latest_dsr(scoped_shop) if x["shop_id"] in allowed]
    return {
        "summary": operations_service.summary(days, shop_ids=allowed),
        "trend": operations_service.trend(days, shop_ids=allowed),
        "shops": operations_service.per_shop(days, shop_ids=allowed),
        "dsr": dsr_rows,
        "alerts": [x for x in operations_service.unresolved_alerts(50) if not x["shop_id"] or x["shop_id"] in allowed][:10],
        "commerce": commerce_service.summary(allowed_shop_ids=allowed, shop_id=scoped_shop),
        "data_sync": {
            "dsr": {
                "status": "connected" if dsr_rows else "never",
                "source": "connected" if dsr_rows else "pending",
                "last_captured_at": max(
                    (row.get("captured_at") for row in dsr_rows if row.get("captured_at")),
                    default=None,
                ),
            },
            "commerce": commerce_service.latest_sync_overview(allowed_shop_ids=allowed, shop_id=scoped_shop),
            "quality_completeness": operations_service.quality_completeness(scoped_shop, shop_ids=allowed, rows=dsr_rows),
        },
        "diagnosis": diagnosis_service.latest_diagnosis(shop_id=shop_id, allowed_shop_ids=allowed),
        "actions": diagnosis_service.list_action_items(
            shop_id=scoped_shop,
            allowed_shop_ids=allowed,
            status="open",
            limit=20,
        ),
        "collaboration_model": {
            "auto": "低风险重复动作可自动执行并审计",
            "semi_auto": "AI 起草，人工一键确认后执行",
            "human_ai": "高风险仅建议，人工决策负责",
        },
    }



@app.get("/api/dsr")
def list_dsr(shop_id: str = "all", user=Depends(require("dashboard.read"))):
    """返回各店铺最新质量快照（经典 DSR + 扩展指标）；无数据时列表为空，UI 显示待接入。"""
    allowed = allowed_shops(user, shop_id)
    rows = operations_service.latest_dsr(None if shop_id == "all" else shop_id)
    if allowed is not None:
        rows = [x for x in rows if x["shop_id"] in allowed]
    return {
        "items": rows,
        "source": "connected" if rows else "pending",
    }


@app.post("/api/dsr/sync")
def sync_dsr(body: DsrSyncBody, request: Request, user=Depends(require("report.generate"))):
    """手动同步店铺质量快照（经典 DSR + 扩展官方评分）。只读采集，不写假分。"""
    prefer_browser = bool(config.get("dsr.prefer_browser", True))
    requested = (body.shop_id or "all").strip() or "all"
    if requested != "all":
        allowed = allowed_shops(user, requested)
        if allowed is not None and requested not in allowed:
            raise HTTPException(status_code=403, detail="未授权该店铺")
        try:
            item = operations_service.sync_shop_dsr(requested, prefer_browser=prefer_browser)
        except Exception as exc:
            create_operational_alert(
                "dsr", "DSR 手动同步失败", str(exc)[:500], shop_id=requested, severity="warning"
            )
            raise HTTPException(status_code=502, detail=str(exc)[:300])
        audit(request, user, "sync", "dsr", shop_id=requested, detail={"status": item.get("status")})
        return {"total": 1, "ok": 1, "failed": 0, "items": [item]}

    allowed = allowed_shops(user, "all")
    shop_ids = None if allowed is None else sorted(allowed)
    if allowed is not None and not shop_ids:
        raise HTTPException(status_code=403, detail="没有可同步的授权店铺")
    result = operations_service.sync_all_dsr(shop_ids=shop_ids, prefer_browser=prefer_browser)
    audit(
        request,
        user,
        "sync",
        "dsr",
        shop_id="all",
        detail={"total": result.get("total"), "ok": result.get("ok"), "failed": result.get("failed")},
    )
    return result


@app.get("/api/service-data")
def get_service_data(shop_id: str = "all", user=Depends(require("dashboard.read"))):
    """官方「服务数据」最新快照（服务概览 + 服务体验分 + 店铺评分·数据赋能运营）。

    无数据时 snapshot 为 null，UI 显示"待同步"，绝不伪造。
    """
    allowed = allowed_shops(user, shop_id)
    target = None if shop_id == "all" else shop_id
    if target is not None and allowed is not None and target not in allowed:
        raise HTTPException(status_code=403, detail="未授权该店铺")
    if target is None:
        # all：取授权范围内每个店铺的最新快照
        from database import db_manager as _dbm

        rows = _dbm.get_all_accounts_with_details() or []
        seen = set()
        snapshots = []
        for row in rows:
            if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
                continue
            sid = str(row.get("shop_id") or "")
            if not sid or sid in seen:
                continue
            if allowed is not None and sid not in allowed:
                continue
            seen.add(sid)
            snap = service_data_service.latest(sid)
            if snap:
                snapshots.append(snap)
        return {"snapshot": snapshots[0] if len(snapshots) == 1 else None, "snapshots": snapshots,
                "source": "connected" if snapshots else "pending"}
    snapshot = service_data_service.latest(target)
    return {"snapshot": snapshot, "source": "connected" if snapshot else "pending"}


@app.get("/api/service-data/trend")
def get_service_data_trend(days: int = 30, shop_id: str = "all", user=Depends(require("dashboard.read"))):
    """官方近 N 天服务日序列（mallMonthServiceData），率值已归一为百分数。"""
    allowed = allowed_shops(user, shop_id)
    target = None if shop_id == "all" else shop_id
    if target is not None and allowed is not None and target not in allowed:
        raise HTTPException(status_code=403, detail="未授权该店铺")
    if target is None:
        from database import db_manager as _dbm

        rows = _dbm.get_all_accounts_with_details() or []
        sids = []
        seen = set()
        for row in rows:
            if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
                continue
            sid = str(row.get("shop_id") or "")
            if not sid or sid in seen:
                continue
            if allowed is not None and sid not in allowed:
                continue
            seen.add(sid)
            sids.append(sid)
        target = sids[0] if len(sids) == 1 else (sids[0] if sids else None)
        if target is None:
            return {"days": [], "source": "pending"}
    return {"days": service_data_service.trend(target, days), "source": "connected"}


@app.post("/api/service-data/sync")
def sync_service_data(body: ServiceDataSyncBody, request: Request, user=Depends(require("report.generate"))):
    """手动同步官方服务数据（浏览器只读采集，不写平台、不造假数）。"""
    requested = (body.shop_id or "all").strip() or "all"
    if requested != "all":
        allowed = allowed_shops(user, requested)
        if allowed is not None and requested not in allowed:
            raise HTTPException(status_code=403, detail="未授权该店铺")
        try:
            item = service_data_service.sync_shop_service_data(requested)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)[:300])
        audit(request, user, "sync", "service_data", shop_id=requested, detail={"status": item.get("status")})
        return {"total": 1, "ok": 1, "failed": 0, "items": [item]}

    allowed = allowed_shops(user, "all")
    shop_ids = None if allowed is None else sorted(allowed)
    if allowed is not None and not shop_ids:
        raise HTTPException(status_code=403, detail="没有可同步的授权店铺")
    result = service_data_service.sync_all_service_data(shop_ids=shop_ids)
    audit(
        request,
        user,
        "sync",
        "service_data",
        shop_id="all",
        detail={"total": result.get("total"), "ok": result.get("ok"), "failed": result.get("failed")},
    )
    return result


@app.post("/api/accounts/login")
async def add_account(body: AccountLoginBody, request: Request, user=Depends(require("account.manage"))):
    async with _account_login_lock:
        try:
            result = await login_pdd(body.username, body.password, headless=body.headless)
        except PDDLoginError as exc:
            create_operational_alert("account", "拼多多账号登录失败", str(exc), severity="error")
            raise HTTPException(502, str(exc))
        except Exception as exc:
            create_operational_alert("account", "拼多多账号登录异常", str(exc), severity="error")
            raise HTTPException(502, "拼多多登录异常；请检查网络并在弹出的浏览器中完成验证后重试")
    if not result:
        raise HTTPException(502, "拼多多登录失败；如出现验证码，请在弹出的浏览器中完成后重试")
    try:
        account = persist_pdd_account(result)
    except CredentialStoreError:
        create_operational_alert(
            "account", "拼多多凭据安全存储失败",
            "macOS Keychain 不可用或被锁定；账号未写入 SQLite 明文",
            severity="error",
        )
        raise HTTPException(503, "macOS Keychain 不可用；请解锁登录钥匙串后重试")
    except Exception as exc:
        raise HTTPException(500, "账号信息写入失败")
    audit(request, user, "login", "pdd_account", account["user_id"], account["shop_id"], {"username": account["username"]})
    return account


@app.post("/api/accounts/{shop_id}/{user_id}/verify")
async def verify_account(shop_id: str, user_id: str, request: Request, user=Depends(require("account.manage"))):
    allowed_shops(user, shop_id)
    account = db_manager.get_account("pinduoduo", shop_id, user_id)
    if not account:
        raise HTTPException(404, "账号不存在")
    if not account.get("credentials_available") or not account.get("password"):
        raise HTTPException(409, "账号 Keychain 凭据不可用；请重新添加账号")
    try:
        async with _account_login_lock:
            result = await login_pdd(account["username"], account["password"], headless=False)
    except PDDLoginError as exc:
        create_operational_alert(
            "account",
            "拼多多账号验证失败",
            str(exc),
            shop_id=shop_id,
            severity="error",
        )
        db_manager.update_account_status("pinduoduo", shop_id, user_id, 3)
        raise HTTPException(502, str(exc))
    except Exception as exc:
        create_operational_alert(
            "account",
            "拼多多账号验证异常",
            str(exc),
            shop_id=shop_id,
            severity="error",
        )
        raise HTTPException(502, "账号验证异常；请检查网络并完成浏览器验证后重试")
    if not result:
        db_manager.update_account_status("pinduoduo", shop_id, user_id, 3)
        raise HTTPException(502, "账号验证失败")
    try:
        updated = persist_pdd_account(result)
    except CredentialStoreError:
        create_operational_alert(
            "account",
            "拼多多凭据安全存储失败",
            "macOS Keychain 不可用或被锁定；账号未写入 SQLite 明文",
            shop_id=shop_id,
            severity="error",
        )
        raise HTTPException(503, "macOS Keychain 不可用；请解锁登录钥匙串后重试")
    except Exception:
        raise HTTPException(500, "账号信息写入失败")
    audit(request, user, "verify", "pdd_account", user_id, shop_id)
    return updated


@app.delete("/api/accounts/{shop_id}/{user_id}")
def delete_account(shop_id: str, user_id: str, request: Request, user=Depends(require("account.manage"))):
    allowed_shops(user, shop_id)
    runtime_manager.stop(shop_id, user_id)
    if not db_manager.delete_account("pinduoduo", shop_id, user_id):
        raise HTTPException(404, "账号不存在")
    audit(request, user, "delete", "pdd_account", user_id, shop_id)
    return {"ok": True}


@app.get("/api/shops")
def shops(user=Depends(require("shop.read"))):
    allowed = allowed_shops(user)
    rows = db_manager.get_all_accounts_with_details() or []
    sanitized = []
    for row in rows:
        if allowed is not None and str(row.get("shop_id")) not in allowed:
            continue
        sanitized.append(public_account_row(row))
    return {"items": sanitized, "runtime": runtime_manager.status(allowed)}


@app.get("/api/conversations")
def conversations(limit: int = 100, shop_id: str = "all", user=Depends(require("conversation.read"))):
    allowed = allowed_shops(user, shop_id)
    rows = operations_service.recent_messages(min(limit, 500), None if shop_id == "all" else shop_id)
    if allowed is not None:
        rows = [x for x in rows if x["shop_id"] in allowed]
    for row in rows:
        if row.get("received_at"):
            row["received_at"] = row["received_at"].isoformat()
    return {"items": rows}


@app.get("/api/conversations/threads")
def conversation_threads(limit: int = 100, shop_id: str = "all", user=Depends(require("conversation.read"))):
    """智能会话左栏：按买家聚合的会话线程（含历史咨询归并）。"""
    allowed = allowed_shops(user, shop_id)
    rows = operations_service.conversation_threads(min(limit, 300), None if shop_id == "all" else shop_id)
    if allowed is not None:
        rows = [x for x in rows if x["shop_id"] in allowed]
    for row in rows:
        for key in ("last_received_at", "first_received_at"):
            if row.get(key):
                row[key] = row[key].isoformat()
    return {"items": rows}


@app.get("/api/conversations/thread")
def conversation_thread(shop_id: str, buyer_uid: str, limit: int = 500, user=Depends(require("conversation.read"))):
    """单个买家的完整本地会话历史（含此前所有咨询），按时间升序。"""
    allowed_shops(user, shop_id)
    rows = operations_service.conversation_messages(shop_id, buyer_uid, min(limit, 1000))
    for row in rows:
        for key in ("received_at", "replied_at"):
            if row.get(key):
                row[key] = row[key].isoformat()
    return {"items": rows}


_CONVERSATION_TOPICS = (
    ("发货/物流", ("发货", "物流", "快递", "运单", "到货", "几天", "什么时候发", "催")),
    ("退款/售后", ("退款", "退货", "售后", "换货", "维修", "赔", "投诉")),
    ("地址修改", ("地址", "改地址", "收货人", "写错")),
    ("商品咨询", ("尺码", "尺寸", "规格", "颜色", "材质", "怎么用", "适合", "区别")),
    ("优惠/价格", ("优惠", "便宜", "价格", "券", "折扣", "活动", "降价")),
    ("订单查询", ("订单", "拍错", "取消", "下单", "付款")),
)


def _conversation_topics(messages: List[Dict[str, Any]]) -> List[str]:
    text = " ".join(str(m.get("content") or "") for m in messages)
    return [name for name, words in _CONVERSATION_TOPICS if any(w in text for w in words)]


def _faq_suggestions(shop_raw_id: str, question: str, limit: int = 3) -> List[Dict[str, Any]]:
    """基于最近买家问题从知识库检索推荐回答；按二元字符重合度排序。"""
    question = (question or "").strip()
    if not question:
        return []
    service = KnowledgeService(config_obj=config, database_manager=db_manager)
    try:
        customer = service.list_customer_service_by_shop(shop_raw_id)
        platform = service.list_platform_knowledge(shop_raw_id, include_disabled=False)
    except Exception:
        return []
    grams = {question[i:i + 2] for i in range(len(question) - 1) if question[i:i + 2].strip()}
    if not grams:
        return []
    scored = []
    for row in list(customer) + list(platform):
        blob = f"{row.title}\n{row.content}"
        score = sum(1 for g in grams if g in blob)
        if score > 0:
            scored.append((score, row))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [
        {"title": row.title, "content": (row.content or "")[:600], "score": score}
        for score, row in scored[:limit]
    ]


def _conversation_summary(profile: Dict[str, Any], messages: List[Dict[str, Any]], orders: List[Dict[str, Any]]) -> str:
    """规则式会话小结：只陈述本地真实记录，不引入模型猜测。"""
    if not messages:
        return "暂无会话记录。"
    lines = []
    topics = _conversation_topics(messages)
    lines.append(
        f"买家「{profile.get('buyer') or '未知'}」累计 {profile.get('total_messages', len(messages))} 条消息"
        + (f"，今日 {profile['today_messages']} 条" if profile.get("today_messages") else "")
        + (f"，主要涉及：{('、'.join(topics))}" if topics else "")
        + "。"
    )
    last_inbound = next((m for m in reversed(messages) if m.get("content")), None)
    if last_inbound:
        lines.append(f"最近咨询：{str(last_inbound['content'])[:80]}")
    handled = []
    if profile.get("ai_replied"):
        handled.append(f"AI 自动回复 {profile['ai_replied']} 条")
    if profile.get("manual_replied"):
        handled.append(f"人工回复 {profile['manual_replied']} 条")
    if profile.get("transferred"):
        handled.append(f"转人工 {profile['transferred']} 次")
    if handled:
        lines.append("处理情况：" + "，".join(handled) + "。")
    if profile.get("pending"):
        lines.append(f"⚠️ 当前有 {profile['pending']} 条消息待人工处理。")
    if orders:
        o = orders[0]
        lines.append(f"最近订单：{str(o.get('goods_name') or '')[:40]}（{o.get('status_display') or o.get('status_name') or o.get('status') or '状态未知'}）。")
    return "\n".join(lines)


@app.get("/api/conversations/context")
def conversation_context(shop_id: str, buyer_uid: str, user=Depends(require("conversation.read"))):
    """智能会话右栏聚合：客户信息 / 最近订单 / 推荐回答 / 会话小结 / SLA。"""
    allowed_shops(user, shop_id)
    profile = operations_service.buyer_profile(shop_id, buyer_uid)
    messages = operations_service.conversation_messages(shop_id, buyer_uid, limit=200)

    # 最近订单：先按买家昵称匹配（拼多多订单仅保存脱敏昵称）；匹配不到时
    # 回退展示店铺最近订单并如实标记 matched=False，不假装是该买家的。
    orders: List[Dict[str, Any]] = []
    orders_matched = False
    if has_permission(user["role"], "order.read"):
        nickname = str(profile.get("buyer") or "").strip()
        if nickname and nickname != str(buyer_uid):
            orders = commerce_service.list_orders(shop_id=shop_id, query_text=nickname, limit=5)
            orders_matched = bool(orders)
        if not orders:
            orders = commerce_service.list_orders(shop_id=shop_id, limit=5)

    faq: List[Dict[str, Any]] = []
    if has_permission(user["role"], "knowledge.read"):
        last_question = next((m["content"] for m in reversed(messages) if m.get("content")), "")
        faq = _faq_suggestions(shop_id, last_question)

    local_sla = operations_service.summary(days=1, shop_id=shop_id)
    official = None
    try:
        official_snapshot = service_data_service.latest(shop_id)
    except Exception:
        official_snapshot = None
    if official_snapshot:
        overview = official_snapshot.get("overview") or {}
        serve = official_snapshot.get("serve_score") or {}
        official = {
            "manu_reply_rate_3min": overview.get("manu_reply_rate_3min"),
            "reply_rate_3min_threshold": overview.get("reply_rate_3min_threshold"),
            "manu_reply_rate_30s": overview.get("manu_reply_rate_30s"),
            "artificial_response_time": overview.get("artificial_response_time"),
            "cstmr_serv_score": serve.get("cstmr_serv_score"),
            "captured_at": official_snapshot.get("captured_at"),
        }

    summary_text = _conversation_summary(profile, messages, orders if orders_matched else [])
    for key in ("first_contact_at", "last_contact_at"):
        if profile.get(key):
            profile[key] = profile[key].isoformat()
    return {
        "customer": profile,
        "recent_orders": {"items": orders, "matched": orders_matched},
        "faq": {"items": faq},
        "summary": {"text": summary_text, "generated_by": "rules"},
        "sla": {"local": local_sla, "official": official},
    }


@app.post("/api/conversations/reply")
def manual_reply(body: ManualReplyBody, request: Request, user=Depends(require("conversation.reply"))):
    from Channel.pinduoduo.utils.API.send_message import SendMessage
    row = next((x for x in operations_service.recent_messages(1000) if x["id"] == body.message_id), None)
    if not row:
        raise HTTPException(404, "消息不存在")
    allowed_shops(user, row["shop_id"])
    if not row.get("account_user_id") or not row.get("buyer_uid"):
        raise HTTPException(400, "该消息缺少回复所需账号或买家标识")
    # Capture pre-send state for correction learning (row is a detached dict snapshot).
    prior_status = str(row.get("status") or "")
    prior_handler = str(row.get("handler") or "")
    prior_reply = str(row.get("reply") or "").strip()
    prior_error = str(row.get("error_message") or "").strip()
    inbound = str(row.get("content") or "").strip()

    result = SendMessage(row["shop_id"], row["account_user_id"]).send_text(row["buyer_uid"], body.content)
    success = isinstance(result, dict) and bool(result.get("success"))
    if not success:
        raise HTTPException(502, "拼多多消息发送失败")
    from database.models import MessageRecord
    with db_manager.session_scope() as session:
        record = session.get(MessageRecord, body.message_id)
        if record:
            from datetime import datetime
            record.outbound_content = body.content
            record.handler = "manual"
            record.status = "replied"
            record.success = True
            record.error_message = None
            record.replied_at = datetime.now()
            record.response_time_ms = max(0, int((record.replied_at - record.received_at).total_seconds() * 1000)) if record.received_at else None
    learning = _record_manual_reply_learning(
        row=row,
        corrected_reply=body.content,
        actor=_agent_actor(user),
        prior_status=prior_status,
        prior_handler=prior_handler,
        prior_reply=prior_reply,
        prior_error=prior_error,
        inbound=inbound,
    )
    audit(
        request,
        user,
        "reply",
        "conversation",
        body.message_id,
        row["shop_id"],
        {
            "buyer": row["buyer_uid"],
            "learning_feedback_id": (learning or {}).get("feedback_id"),
            "learning_proposal_id": (learning or {}).get("proposal_id"),
        },
    )
    return {"ok": True, "learning": learning or {}}


@app.post("/api/conversations/transfer")
def transfer_conversation(body: TransferBody, request: Request, user=Depends(require("conversation.reply"))):
    from Channel.pinduoduo.utils.API.send_message import SendMessage
    row = next((x for x in operations_service.recent_messages(1000) if x["id"] == body.message_id), None)
    if not row:
        raise HTTPException(404, "消息不存在")
    allowed_shops(user, row["shop_id"])
    sender = SendMessage(row["shop_id"], row["account_user_id"])
    target = body.target_cs_uid
    if not target:
        cs_list = sender.getAssignCsList() or {}
        own = f"cs_{row['shop_id']}_{row['account_user_id']}"
        target = next((uid for uid in cs_list if uid != own), None)
    if not target:
        raise HTTPException(409, "当前没有可转接客服")
    result = sender.move_conversation(row["buyer_uid"], target)
    if not isinstance(result, dict) or not result.get("success"):
        raise HTTPException(502, "会话转接失败")
    from database.models import MessageRecord
    with db_manager.session_scope() as session:
        record = session.get(MessageRecord, body.message_id)
        if record:
            record.handler = "manual"
            record.status = "transferred"
            record.success = True
            record.transferred = True
    audit(request, user, "transfer", "conversation", body.message_id, row["shop_id"], {"target": target})
    return {"ok": True, "target_cs_uid": target}


@app.get("/api/alerts")
def alerts(user=Depends(require("alert.read"))):
    allowed = allowed_shops(user)
    rows = operations_service.unresolved_alerts(200)
    if allowed is not None:
        rows = [x for x in rows if not x["shop_id"] or x["shop_id"] in allowed]
    for row in rows:
        if row.get("created_at"):
            row["created_at"] = row["created_at"].isoformat()
    return {"items": rows}


@app.post("/api/alerts/{alert_id}/resolve")
def resolve_alert(alert_id: int, request: Request, user=Depends(require("alert.resolve"))):
    rows = {x["id"]: x for x in operations_service.unresolved_alerts(500)}
    row = rows.get(alert_id)
    if not row:
        raise HTTPException(404, "告警不存在")
    allowed_shops(user, row.get("shop_id"))
    operations_service.resolve_alert(alert_id)
    audit(request, user, "resolve", "alert", alert_id, row.get("shop_id"))
    return {"ok": True}


@app.get("/api/runtime")
def runtime(user=Depends(require("shop.read"))):
    return {"items": runtime_manager.status(allowed_shops(user))}


@app.post("/api/runtime/start")
def runtime_start(body: RuntimeBody, request: Request, user=Depends(require("runtime.control"))):
    allowed_shops(user, body.shop_id)
    try:
        result = runtime_manager.start(body.shop_id, body.user_id)
    except RuntimeReadinessError as exc:
        raise HTTPException(status_code=409, detail=f"自动回复尚未就绪：{'；'.join(exc.issues)}") from exc
    audit(request, user, "start", "runtime", body.user_id, body.shop_id)
    return result


@app.post("/api/runtime/stop")
def runtime_stop(body: RuntimeBody, request: Request, user=Depends(require("runtime.control"))):
    allowed_shops(user, body.shop_id)
    result = runtime_manager.stop(body.shop_id, body.user_id)
    audit(request, user, "stop", "runtime", body.user_id, body.shop_id)
    return result


@app.post("/api/runtime/start-all")
def runtime_start_all(request: Request, user=Depends(require("runtime.control"))):
    allowed = allowed_shops(user)
    result = runtime_manager.start_all(allowed)
    audit(request, user, "start_all", "runtime", detail={"count": len(result)})
    return {"items": result}


@app.post("/api/runtime/stop-all")
def runtime_stop_all(request: Request, user=Depends(require("runtime.control"))):
    allowed = allowed_shops(user)
    result = runtime_manager.stop_all(allowed)
    audit(request, user, "stop_all", "runtime", detail={"count": len(result)})
    return {"items": result}


@app.get("/api/commerce/summary")
def commerce_summary(
    shop_id: Optional[str] = None,
    user=Depends(require_any("order.read", "aftersales.read", "ticket.read", "appeal.read")),
):
    allowed = allowed_shops(user, shop_id)
    result = dict(commerce_service.summary(allowed_shop_ids=allowed, shop_id=shop_id))
    readable = {
        permission for permission in ("order.read", "aftersales.read", "ticket.read", "appeal.read")
        if has_permission(user["role"], permission)
    }
    if "order.read" not in readable:
        result["orders"] = 0
    if "aftersales.read" not in readable:
        result["after_sales"] = 0
        result["after_sales_due"] = 0
    if "ticket.read" not in readable:
        result["tickets"] = 0
        result["tickets_due"] = 0
    if "appeal.read" not in readable:
        result["appeals"] = 0
        result["appeals_due"] = 0
        result["evidence_required"] = 0
    if not {"aftersales.read", "ticket.read", "appeal.read"}.issubset(readable):
        # 当前聚合值跨越三类资源；权限不完整时宁可隐藏，也不泄漏其他队列规模。
        result["work_items_in_progress"] = 0
        result["work_items_open"] = 0
        result["workbench_awaiting_official"] = 0
        result["workbench_second_hit"] = 0
        result["workbench_ai_suggested"] = 0
        result["workbench_runtime_hits"] = 0
        result["workbench_tier_auto"] = 0
        result["workbench_tier_semi_auto"] = 0
        result["workbench_tier_human_ai"] = 0
    return result


@app.get("/api/orders")
def orders(shop_id: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None, limit: int = 200, user=Depends(require("order.read"))):
    allowed = allowed_shops(user, shop_id)
    return {"items": commerce_service.list_orders(allowed_shop_ids=allowed, shop_id=shop_id, status=status, query_text=q, limit=limit)}


@app.post("/api/orders/sync")
def sync_orders(body: CommerceSyncBody, request: Request, user=Depends(require("order.sync"))):
    allowed_shops(user, body.shop_id)
    result = sync_commerce_resource("orders", body)
    audit(request, user, "sync", "orders", shop_id=body.shop_id, detail={"fetched": result["fetched"], "stored": result["stored"]})
    return result


@app.get("/api/aftersales")
def aftersales(shop_id: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None, limit: int = 200, user=Depends(require("aftersales.read"))):
    allowed = allowed_shops(user, shop_id)
    return {"items": commerce_service.list_after_sales(allowed_shop_ids=allowed, shop_id=shop_id, status=status, query_text=q, limit=limit)}


@app.post("/api/aftersales/sync")
def sync_aftersales(body: CommerceSyncBody, request: Request, user=Depends(require("aftersales.manage"))):
    allowed_shops(user, body.shop_id)
    result = sync_commerce_resource("after_sales", body)
    audit(request, user, "sync", "after_sales", shop_id=body.shop_id, detail={"fetched": result["fetched"], "stored": result["stored"]})
    return result


@app.get("/api/work-orders")
def work_orders(shop_id: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None, limit: int = 200, user=Depends(require("ticket.read"))):
    allowed = allowed_shops(user, shop_id)
    return {"items": commerce_service.list_tickets(allowed_shop_ids=allowed, shop_id=shop_id, status=status, query_text=q, limit=limit)}


@app.post("/api/work-orders/sync")
def sync_work_orders(body: CommerceSyncBody, request: Request, user=Depends(require("ticket.manage"))):
    allowed_shops(user, body.shop_id)
    result = sync_commerce_resource("tickets", body)
    audit(request, user, "sync", "service_ticket", shop_id=body.shop_id, detail={"fetched": result["fetched"], "stored": result["stored"]})
    return result


@app.get("/api/appeals")
def appeals(shop_id: Optional[str] = None, kind: Optional[str] = None, q: Optional[str] = None, limit: int = 200, user=Depends(require("appeal.read"))):
    allowed = allowed_shops(user, shop_id)
    return {"items": commerce_service.list_appeals(allowed_shop_ids=allowed, shop_id=shop_id, kind=kind, query_text=q, limit=limit)}


@app.post("/api/appeals/sync")
def sync_appeals(body: CommerceSyncBody, request: Request, user=Depends(require("appeal.manage"))):
    allowed_shops(user, body.shop_id)
    result = sync_commerce_resource("appeals", body)
    audit(request, user, "sync", "appeal", shop_id=body.shop_id, detail={"kind": body.appeal_kind, "fetched": result["fetched"], "stored": result["stored"]})
    return result


@app.get("/api/commerce/workbench")
def commerce_workbench(
    shop_id: Optional[str] = None,
    resource_type: Optional[str] = None,
    workflow_status: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 300,
    user=Depends(require_any("aftersales.read", "ticket.read", "appeal.read")),
):
    allowed = allowed_shops(user, shop_id)
    if resource_type:
        require_commerce_resource_permission(user, resource_type, "read")
    try:
        items = commerce_service.list_workbench(
            allowed_shop_ids=allowed, shop_id=shop_id, resource_type=resource_type,
            workflow_status=workflow_status, query_text=q, limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not resource_type:
        readable_types = {
            item_type for item_type in COMMERCE_RESOURCE_PERMISSIONS
            if has_permission(user["role"], COMMERCE_RESOURCE_PERMISSIONS[item_type]["read"])
        }
        items = [item for item in items if item.get("resource_type") in readable_types]
    return {"items": items}


@app.put("/api/commerce/workbench")
def save_commerce_workbench(
    body: CommerceWorkItemBody,
    request: Request,
    user=Depends(require_any("aftersales.manage", "ticket.manage", "appeal.manage")),
):
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    payload = body.model_dump(exclude={"shop_id", "resource_type", "external_id"})
    payload["evidence_checklist"] = [item.model_dump() for item in body.evidence_checklist]
    try:
        result = commerce_service.save_work_item(
            body.shop_id, body.resource_type, body.external_id, payload,
            actor=str(user.get("username") or "operator"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(
        request, user, "save_draft", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        {
            "workflow_status": result["workflow_status"],
            "priority": result["priority"],
            "evidence_completed": result["evidence_completed"],
            "evidence_total": result["evidence_total"],
            "draft_length": len(result.get("draft_text") or ""),
        },
    )
    return result


@app.post("/api/commerce/workbench/batch")
def batch_commerce_workbench(
    body: WorkbenchBatchBody,
    request: Request,
    user=Depends(require_any("aftersales.manage", "ticket.manage", "appeal.manage")),
):
    """Batch internal triage (assignee / priority / stage / note). Never platform writes."""
    patch: Dict[str, Any] = {}
    if body.assignee is not None or body.clear_assignee:
        patch["assignee"] = None if body.clear_assignee else body.assignee
    if body.priority_override is not None or body.clear_priority_override:
        patch["priority_override"] = None if body.clear_priority_override else body.priority_override
    if body.workflow_status is not None:
        patch["workflow_status"] = body.workflow_status
    if body.append_internal_note is not None and str(body.append_internal_note).strip():
        patch["append_internal_note"] = body.append_internal_note
    if not patch:
        raise HTTPException(400, "请至少指定一项批量修改（负责人 / 优先级 / 阶段 / 备注）")

    # Pre-filter by shop scope + resource manage permission; soft-fail unauthorized items.
    authorized_items: List[Dict[str, Any]] = []
    pre_results: List[Dict[str, Any]] = []
    for item in body.items:
        ref = {
            "shop_id": item.shop_id,
            "resource_type": item.resource_type,
            "external_id": item.external_id,
        }
        try:
            require_commerce_resource_permission(user, item.resource_type, "manage")
            allowed_shops(user, item.shop_id)
            authorized_items.append(ref)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "无权限"
            pre_results.append({**ref, "ok": False, "error": detail})

    try:
        result = commerce_service.batch_triage_work_items(
            authorized_items,
            patch=patch,
            actor=str(user.get("username") or "operator"),
        ) if authorized_items else {
            "total": 0,
            "updated": 0,
            "failed": 0,
            "patch_fields": sorted(patch.keys()),
            "platform_mutated": False,
            "can_submit": False,
            "results": [],
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    # Merge pre-auth failures
    merged_results = list(pre_results) + list(result.get("results") or [])
    updated = int(result.get("updated") or 0)
    failed = int(result.get("failed") or 0) + len(pre_results)
    total = len(body.items)
    response = {
        "total": total,
        "updated": updated,
        "failed": failed,
        "patch_fields": result.get("patch_fields") or sorted(patch.keys()),
        "platform_mutated": False,
        "can_submit": False,
        "results": merged_results,
    }
    # Audit summary only — never draft body / notes content.
    audit(
        request, user, "batch_triage", "commerce_work_item",
        f"batch:{total}", None,
        {
            "total": total,
            "updated": updated,
            "failed": failed,
            "patch_fields": response["patch_fields"],
            "platform_mutated": False,
        },
    )
    return response


@app.post("/api/commerce/workbench/preview")
def preview_commerce_workbench(
    body: CommercePreviewBody,
    request: Request,
    user=Depends(require_any("aftersales.manage", "ticket.manage", "appeal.manage")),
):
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = commerce_service.preview_work_item(
            body.shop_id, body.resource_type, body.external_id,
            action_type=body.action_type, actor=str(user.get("username") or "operator"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(
        request, user, "preview", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        {
            "action_type": body.action_type,
            "can_handoff": result["can_handoff"],
            "blocking_count": len(result["blocking_reasons"]),
            "preview_key_prefix": result["preview_key"][:12],
            "production_mutation_enabled": False,
        },
    )
    return result


@app.get("/api/users")
def users(user=Depends(require("user.manage"))):
    return {"items": admin_repository.list_users()}


@app.post("/api/users")
def create_user(body: UserBody, request: Request, user=Depends(require("user.manage"))):
    if user["role"] != "owner" and body.role in {"owner", "admin"}:
        raise HTTPException(403, "只有所有者可以创建管理员或所有者")
    try:
        result = admin_repository.create_user(body.username, body.display_name, body.password, body.role, body.shop_ids)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "user", result["id"], detail={"username": result["username"], "role": result["role"], "shops": result["shop_ids"]})
    return result


@app.patch("/api/users/{user_id}")
def update_user(user_id: int, body: UserPatch, request: Request, user=Depends(require("user.manage"))):
    target = next((x for x in admin_repository.list_users() if x["id"] == user_id), None)
    if not target:
        raise HTTPException(404, "用户不存在")
    if target["role"] == "owner" and user["role"] != "owner":
        raise HTTPException(403, "管理员不能修改所有者")
    if target["role"] == "owner" and body.role is not None and body.role != "owner":
        owners = [x for x in admin_repository.list_users() if x["role"] == "owner" and x["active"]]
        if len(owners) <= 1:
            raise HTTPException(400, "不能降级最后一个所有者")
    if target["role"] == "owner" and body.active is False:
        owners = [x for x in admin_repository.list_users() if x["role"] == "owner" and x["active"]]
        if len(owners) <= 1:
            raise HTTPException(400, "不能停用最后一个所有者")
    if body.role in {"owner", "admin"} and user["role"] != "owner":
        raise HTTPException(403, "只有所有者可以授予管理员以上角色")
    if user_id == user["id"] and body.active is False:
        raise HTTPException(400, "不能停用当前登录账号")
    try:
        result = admin_repository.update_user(user_id, **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "update", "user", user_id, detail=body.model_dump(exclude_unset=True))
    return result


@app.get("/api/audit")
def audit_logs(limit: int = 200, user=Depends(require("audit.read"))):
    return {"items": admin_repository.list_audit(min(limit, 500))}




@app.get("/api/diagnosis")
def list_diagnosis(limit: int = 20, shop_id: str = "all", user=Depends(require("dashboard.read"))):
    allowed = allowed_shops(user, None if shop_id == "all" else shop_id)
    return {
        "items": diagnosis_service.list_diagnoses(
            shop_id=shop_id,
            allowed_shop_ids=allowed,
            limit=limit,
        ),
        "latest": diagnosis_service.latest_diagnosis(shop_id=shop_id, allowed_shop_ids=allowed),
    }


@app.post("/api/diagnosis/run")
def run_diagnosis(body: DiagnosisRunBody, request: Request, user=Depends(require("report.generate"))):
    allowed = allowed_shops(user, None if body.shop_id == "all" else body.shop_id)
    if allowed is not None and body.shop_id == "all":
        if len(allowed) != 1:
            raise HTTPException(400, "非管理员运行全店诊断时必须选择一个已授权店铺")
        shop_id = next(iter(allowed))
    else:
        shop_id = body.shop_id
    result = diagnosis_service.diagnose_shop(
        shop_id=shop_id,
        days=body.days,
        actor=_agent_actor(user),
        create_actions=body.create_actions,
        create_learning_proposals=body.create_learning_proposals,
        source=body.source or "rules",
        enhance=body.enhance,
    )
    audit(
        request, user, "run", "shop_diagnosis", str(result["id"]),
        None if shop_id == "all" else shop_id,
        detail={
            "findings": len(result.get("findings") or []),
            "actions_created": result.get("actions_created_count", 0),
            "proposals_created": result.get("proposals_created_count", 0),
        },
    )
    return result


@app.get("/api/actions")
def list_actions(
    status: Optional[str] = "open",
    shop_id: str = "all",
    collaboration_tier: Optional[str] = None,
    limit: int = 100,
    user=Depends(require("dashboard.read")),
):
    allowed = allowed_shops(user, None if shop_id == "all" else shop_id)
    return {
        "items": diagnosis_service.list_action_items(
            shop_id=None if shop_id == "all" else shop_id,
            allowed_shop_ids=allowed,
            status=status,
            collaboration_tier=collaboration_tier,
            limit=limit,
        ),
        "collaboration_model": {
            "auto": "自动",
            "semi_auto": "半自动",
            "human_ai": "人工+AI建议",
        },
    }


@app.post("/api/actions")
def create_action(body: ActionItemBody, request: Request, user=Depends(require("alert.resolve"))):
    if body.shop_id:
        allowed_shops(user, body.shop_id)
    try:
        item = diagnosis_service.create_action_item(body.model_dump(), actor=_agent_actor(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "create", "action_item", str(item["id"]), body.shop_id, detail={"title": item["title"]})
    return item


@app.patch("/api/actions/{action_id}")
def patch_action(action_id: int, body: ActionItemPatch, request: Request, user=Depends(require("alert.resolve"))):
    try:
        item = diagnosis_service.update_action_item(
            action_id, body.model_dump(exclude_unset=True), actor=_agent_actor(user),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(request, user, "update", "action_item", str(action_id), item.get("shop_id"), detail=body.model_dump(exclude_unset=True))
    return item


@app.post("/api/commerce/workbench/suggest")
def suggest_commerce_workbench(body: WorkbenchSuggestBody, request: Request, user=Depends(current_user)):
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = diagnosis_service.apply_work_item_suggestion(
            shop_id=body.shop_id,
            resource_type=body.resource_type,
            external_id=body.external_id,
            actor=_agent_actor(user),
            accept_draft=body.accept_draft,
            enhance=body.enhance,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    audit(
        request, user, "suggest", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "collaboration_tier": (result.get("ai_suggestion") or {}).get("collaboration_tier"),
            "auto_executable": False,
            "generated_by": (result.get("ai_suggestion") or {}).get("generated_by"),
        },
    )
    return result


@app.post("/api/commerce/workbench/plan")
def plan_commerce_workbench(body: WorkbenchPlanBody, request: Request, user=Depends(current_user)):
    """Deep Hermes / rules governed execution plan for a workbench item.

    Generates multi-step internal workflow (verify → draft → human review →
    official handoff → result backfill). Never mutates Pinduoduo production
    state and never auto-publishes learning artifacts.
    """
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = diagnosis_service.apply_work_item_execution_plan(
            shop_id=body.shop_id,
            resource_type=body.resource_type,
            external_id=body.external_id,
            actor=_agent_actor(user),
            accept_draft=body.accept_draft,
            enhance=body.enhance,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    plan = result.get("execution_plan") if isinstance(result.get("execution_plan"), dict) else {}
    audit(
        request, user, "plan_execution", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "collaboration_tier": plan.get("collaboration_tier"),
            "generated_by": plan.get("generated_by"),
            "step_count": len(plan.get("steps") or []),
            "auto_executable": False,
            "platform_auto_submit": False,
            "current_step_id": plan.get("current_step_id"),
            "progress_percent": ((plan.get("progress") or {}).get("percent") if isinstance(plan.get("progress"), dict) else None),
        },
    )
    return result


@app.post("/api/commerce/workbench/advance")
def advance_commerce_workbench(
    body: WorkbenchAdvanceBody,
    request: Request,
    user=Depends(current_user),
):
    """Advance agent-owned internal execution steps. Never platform submit.

    mode=single: one step; mode=until_human: run consecutive agent steps and stop
    before human review / official handoff / result backfill.
    """
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    mode = str(body.mode or "single").strip() or "single"
    try:
        if mode == "until_human":
            result = diagnosis_service.run_work_item_execution_until_human(
                shop_id=body.shop_id,
                resource_type=body.resource_type,
                external_id=body.external_id,
                actor=_agent_actor(user),
                note=body.note,
                ensure_plan=bool(body.ensure_plan),
                max_steps=int(body.max_steps or 5),
                enhance=body.enhance,
            )
        else:
            result = diagnosis_service.advance_work_item_execution(
                shop_id=body.shop_id,
                resource_type=body.resource_type,
                external_id=body.external_id,
                actor=_agent_actor(user),
                step_id=body.step_id,
                note=body.note,
                enhance=body.enhance,
            )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    plan = result.get("execution_plan") if isinstance(result.get("execution_plan"), dict) else {}
    step_exec = result.get("step_execution") if isinstance(result.get("step_execution"), dict) else {}
    learning = step_exec.get("learning") if isinstance(step_exec.get("learning"), dict) else {}
    stop_step = result.get("stop_step") if isinstance(result.get("stop_step"), dict) else {}
    audit(
        request, user, "advance_execution", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "mode": mode,
            "step_id": body.step_id or step_exec.get("step_id"),
            "step_kind": step_exec.get("step_kind"),
            "executed": step_exec.get("executed"),
            "draft_updated": step_exec.get("draft_updated"),
            "event": result.get("event") or plan.get("last_event"),
            "step_count": result.get("step_count") if mode == "until_human" else (1 if step_exec else 0),
            "stop_reason": result.get("stop_reason"),
            "stop_step_id": stop_step.get("step_id"),
            "stop_step_kind": stop_step.get("step_kind"),
            "plan_created": result.get("plan_created"),
            "current_step_id": plan.get("current_step_id"),
            "progress_percent": ((plan.get("progress") or {}).get("percent") if isinstance(plan.get("progress"), dict) else None),
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
            "note_length": len(body.note or ""),
            "outcome_note_length": len(str(result.get("outcome_note") or step_exec.get("outcome_note") or "")),
            "learning_feedback_id": learning.get("feedback_id"),
            "learning_proposal_id": learning.get("proposal_id") or step_exec.get("learning_proposal_id"),
            "hermes_assisted": bool(step_exec.get("hermes_assisted")),
            "enhance": body.enhance,
            "readiness": (
                ((step_exec.get("verify") or {}).get("readiness") if isinstance(step_exec.get("verify"), dict) else None)
                or step_exec.get("readiness")
            ),
        },
    )
    return result




@app.post("/api/commerce/workbench/capture-learning")
def capture_commerce_workbench_learning(
    body: WorkbenchCaptureLearningBody,
    request: Request,
    user=Depends(current_user),
):
    """One-click proposal-only learning capture for a workbench item.

    Used after official result backfill when auto-learning was empty, or when
    the learn step was skipped. Never mutates PDD; never auto_publish.
    """
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = diagnosis_service.capture_work_item_learning(
            shop_id=body.shop_id,
            resource_type=body.resource_type,
            external_id=body.external_id,
            actor=_agent_actor(user),
            note=body.note,
            force=bool(body.force),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    learning = result.get("learning") if isinstance(result.get("learning"), dict) else {}
    plan = result.get("execution_plan") if isinstance(result.get("execution_plan"), dict) else {}
    audit(
        request, user, "capture_learning", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "already_captured": bool(result.get("already_captured")),
            "captured": bool(result.get("captured")),
            "event": result.get("event"),
            "source_kind": result.get("source_kind"),
            "learning_feedback_id": learning.get("feedback_id"),
            "learning_proposal_id": learning.get("proposal_id"),
            "learning_memory_id": learning.get("memory_id"),
            "proposal_only": True,
            "auto_publish": False,
            "platform_mutated": False,
            "can_submit": False,
            "force": bool(body.force),
            "note_length": len(body.note or ""),
            "progress_percent": (
                ((plan.get("progress") or {}).get("percent") if isinstance(plan.get("progress"), dict) else None)
            ),
        },
    )
    return result


@app.post("/api/commerce/workbench/confirm")
def confirm_commerce_workbench(
    body: WorkbenchConfirmBody,
    request: Request,
    user=Depends(require_any("aftersales.manage", "ticket.manage", "appeal.manage")),
):
    """Semi-auto confirm: accept internal draft + handoff to official page. Never mutates PDD."""
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = diagnosis_service.confirm_work_item_handoff(
            shop_id=body.shop_id,
            resource_type=body.resource_type,
            external_id=body.external_id,
            preview_key=body.preview_key,
            actor=_agent_actor(user),
            mark_action_done=body.mark_action_done,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    learning = _record_workbench_confirm_learning(
        shop_id=body.shop_id,
        resource_type=body.resource_type,
        external_id=body.external_id,
        item=(result.get("item") or {}),
        actor=_agent_actor(user),
    )
    if learning:
        try:
            progressed = diagnosis_service.sync_work_item_execution_progress(
                shop_id=body.shop_id,
                resource_type=body.resource_type,
                external_id=body.external_id,
                event="learning_captured",
                actor=_agent_actor(user),
                item=(result.get("item") or {}),
                learning=learning or {},
            )
            if progressed:
                if progressed.get("item"):
                    result = {**result, "item": progressed.get("item")}
                if progressed.get("execution_plan"):
                    result = {**result, "execution_plan": progressed.get("execution_plan")}
        except Exception:
            # fail-closed: confirm already succeeded; learning still returned below
            pass
    audit(
        request, user, "confirm_handoff", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "preview_key_prefix": body.preview_key[:12],
            "workflow_status": result.get("workflow_status"),
            "platform_mutated": False,
            "can_submit": False,
            "learning_feedback_id": (learning or {}).get("feedback_id"),
            "learning_proposal_id": (learning or {}).get("proposal_id"),
            "execution_progress_percent": ((result.get("execution_plan") or {}).get("progress") or {}).get("percent")
            if isinstance(result.get("execution_plan"), dict) else None,
        },
    )
    if learning:
        result = {**result, "learning": learning}
    return result




@app.post("/api/commerce/workbench/result")
def record_commerce_workbench_result(
    body: WorkbenchResultBody,
    request: Request,
    user=Depends(require_any("aftersales.manage", "ticket.manage", "appeal.manage")),
):
    """In-system official-result backfill after human platform submission. Never mutates PDD."""
    require_commerce_resource_permission(user, body.resource_type, "manage")
    allowed_shops(user, body.shop_id)
    try:
        result = commerce_service.record_work_item_result(
            body.shop_id,
            body.resource_type,
            body.external_id,
            workflow_status=body.workflow_status,
            result_note=body.result_note,
            actor=str(user.get("username") or "operator"),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    learning = _record_workbench_result_learning(
        shop_id=body.shop_id,
        resource_type=body.resource_type,
        external_id=body.external_id,
        item=(result.get("item") or {}),
        workflow_status=str(result.get("workflow_status") or body.workflow_status or ""),
        result_note=result.get("result_note") if result.get("result_note") is not None else body.result_note,
        actor=_agent_actor(user),
    )
    try:
        progressed = diagnosis_service.sync_work_item_execution_progress(
            shop_id=body.shop_id,
            resource_type=body.resource_type,
            external_id=body.external_id,
            event="result_recorded" if not learning else "learning_captured",
            actor=_agent_actor(user),
            item=(result.get("item") or {}),
            learning=learning or {},
        )
        if progressed:
            if progressed.get("item"):
                result = {**result, "item": progressed.get("item")}
            if progressed.get("execution_plan"):
                result = {**result, "execution_plan": progressed.get("execution_plan")}
    except Exception:
        # fail-closed: result backfill already succeeded
        pass
    audit(
        request, user, "record_result", "commerce_work_item",
        f"{body.resource_type}:{body.external_id}", body.shop_id,
        detail={
            "workflow_status": result.get("workflow_status"),
            "result_note_length": len(result.get("result_note") or ""),
            "platform_mutated": False,
            "can_submit": False,
            "mode": "official_result_backfill",
            "learning_feedback_id": (learning or {}).get("feedback_id"),
            "learning_proposal_id": (learning or {}).get("proposal_id"),
            "execution_progress_percent": ((result.get("execution_plan") or {}).get("progress") or {}).get("percent")
            if isinstance(result.get("execution_plan"), dict) else None,
        },
    )
    if learning:
        result = {**result, "learning": learning}
    return result


@app.get("/api/reports")
def reports(limit: int = 90, user=Depends(require("report.read"))):
    allowed = allowed_shops(user)
    with db_manager.session_scope() as session:
        rows = session.query(DailyReport).order_by(DailyReport.report_date.desc()).limit(min(limit, 365)).all()
        items = []
        for row in rows:
            if allowed is not None:
                # “全部店铺”报告可能包含未授权店铺，非管理员不可读取
                if row.shop_raw_id == "all" or row.shop_raw_id not in allowed:
                    continue
            items.append({
                "id": row.id, "report_date": row.report_date, "shop_id": row.shop_raw_id,
                "title": row.title, "content": row.content_markdown, "output_path": row.output_path,
                "delivered": row.delivered, "created_at": row.created_at.isoformat() if row.created_at is not None else None,
            })
        return {"items": items}


@app.post("/api/reports/generate")
def generate_report(request: Request, shop_id: str = "all", user=Depends(require("report.generate"))):
    allowed = allowed_shops(user, shop_id)
    if allowed is not None and shop_id == "all":
        if len(allowed) != 1:
            raise HTTPException(400, "非管理员生成报告时必须选择一个已授权店铺")
        shop_id = next(iter(allowed))
    obs = load_obsidian_config(config)
    result = operations_service.generate_daily_report(
        report_date=date.today(), shop_id=shop_id,
        vault_path=obs.get("vault_path") if obs.get("enabled") else None,
        root=obs.get("root", "PDD客服"),
    )
    try:
        maybe_notify_daily_report(config, result or {})
    except Exception:
        pass
    audit(request, user, "generate", "report", date.today().isoformat(), None if shop_id == "all" else shop_id)
    return result


# ==================== 转人工规则 · 关键词硬规则 ====================
# 数据源与 PyQt 桌面端 ui/keyword_ui.py 完全一致（keywords 表 / db_manager），
# 运行时由 Message.handlers.keyword_handler.KeywordDetectionHandler 消费。
# 关键词为全局机制（不区分店铺），命中后消息先于 AI 处理，直接转人工。

KEYWORD_MAX_LEN = 100
KEYWORD_IMPORT_LIMIT = 200


class KeywordBody(BaseModel):
    keyword: str = Field(..., max_length=KEYWORD_MAX_LEN * 2)


class KeywordUpdateBody(BaseModel):
    keyword: str = Field(..., max_length=KEYWORD_MAX_LEN * 2)


class KeywordImportBody(BaseModel):
    text: str = Field(..., max_length=20000)


def _require_handoff_manage(user):
    """写操作服务端权限校验：settings.manage（owner/admin）。"""
    if not has_permission(user.get("role", ""), "settings.manage"):
        raise HTTPException(status_code=403, detail="无此操作权限")


def _reload_keyword_handler():
    """关键词变更后热刷新运行时 handler 缓存（若已初始化）。"""
    try:
        import Message as message_pkg
        handler = getattr(message_pkg, "_cached_keyword_handler", None)
        if handler is not None:
            handler.reload_keywords()
    except Exception:
        pass


def _keyword_hit_count():
    """近 7 天由关键词硬规则触发转人工的消息数；无数据返回 None（前端显示"暂无统计"）。"""
    try:
        from database.models import MessageRecord
        with db_manager.session_scope() as session:
            n = (
                session.query(MessageRecord)
                .filter(
                    MessageRecord.handler == "keyword",
                    MessageRecord.received_at >= datetime.now() - timedelta(days=7),
                )
                .count()
            )
            return n if n else None
    except Exception:
        return None


@app.get("/api/handoff/keywords")
def get_handoff_keywords(user=Depends(require("settings.manage"))):
    items = db_manager.get_all_keywords()
    return {
        "items": items,
        "total": len(items),
        "enabled": len(items),  # 当前机制无停用开关，全部生效
        "recent_hits": _keyword_hit_count(),
        "scope": "global",
    }


@app.post("/api/handoff/keywords")
def add_handoff_keyword(body: KeywordBody, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    kw = body.keyword.strip()
    if not kw:
        raise HTTPException(400, "关键词不能为空")
    if len(kw) > KEYWORD_MAX_LEN:
        raise HTTPException(400, f"关键词长度不能超过 {KEYWORD_MAX_LEN} 个字符")
    if not db_manager.add_keyword(kw):
        raise HTTPException(409, f"关键词「{kw}」已存在")
    audit(request, user, "create", "handoff_keyword", kw, detail={"keyword": kw})
    _reload_keyword_handler()
    return {"ok": True, "item": db_manager.get_keyword(kw)}


@app.patch("/api/handoff/keywords/{keyword_id}")
def update_handoff_keyword(keyword_id: int, body: KeywordUpdateBody, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    new_kw = body.keyword.strip()
    if not new_kw:
        raise HTTPException(400, "关键词不能为空")
    if len(new_kw) > KEYWORD_MAX_LEN:
        raise HTTPException(400, f"关键词长度不能超过 {KEYWORD_MAX_LEN} 个字符")
    old = db_manager.get_keyword_by_id(keyword_id)
    if not old:
        raise HTTPException(404, "关键词不存在")
    if not db_manager.update_keyword(old["keyword"], new_kw):
        raise HTTPException(409, f"关键词「{new_kw}」已存在")
    audit(request, user, "update", "handoff_keyword", new_kw, detail={"old": old["keyword"], "new": new_kw})
    _reload_keyword_handler()
    return {"ok": True, "item": db_manager.get_keyword(new_kw)}


@app.delete("/api/handoff/keywords/{keyword_id}")
def delete_handoff_keyword(keyword_id: int, request: Request, user=Depends(require("settings.manage"))):
    _require_handoff_manage(user)
    old = db_manager.get_keyword_by_id(keyword_id)
    if not old:
        raise HTTPException(404, "关键词不存在")
    if not db_manager.delete_keyword(old["keyword"]):
        raise HTTPException(404, "关键词不存在")
    audit(request, user, "delete", "handoff_keyword", old["keyword"], detail={"keyword": old["keyword"]})
    _reload_keyword_handler()
    return {"ok": True}


@app.post("/api/handoff/keywords/import")
def import_handoff_keywords(body: KeywordImportBody, request: Request, user=Depends(require("settings.manage"))):
    """批量导入：换行 / 英文逗号 / 中文逗号切分，自动去空格去重。"""
    _require_handoff_manage(user)
    import re as _re
    parts = [p.strip() for p in _re.split(r"[\n,，]", body.text) if p.strip()]
    if not parts:
        raise HTTPException(400, "未解析到有效关键词")
    if len(parts) > KEYWORD_IMPORT_LIMIT:
        raise HTTPException(400, f"单次最多导入 {KEYWORD_IMPORT_LIMIT} 个关键词（当前 {len(parts)} 个）")
    existing = {item["keyword"] for item in db_manager.get_all_keywords()}
    added, skipped = 0, 0
    seen = set()
    for kw in parts:
        if len(kw) > KEYWORD_MAX_LEN:
            skipped += 1
            continue
        if kw in existing or kw in seen:
            skipped += 1
            continue
        if db_manager.add_keyword(kw):
            added += 1
            seen.add(kw)
        else:
            skipped += 1
    audit(request, user, "import", "handoff_keyword", detail={"added": added, "skipped": skipped})
    if added:
        _reload_keyword_handler()
    return {"ok": True, "added": added, "skipped_duplicate": skipped, "items": db_manager.get_all_keywords()}


if WEB_ROOT.exists():
    app.mount("/assets", StaticFiles(directory=WEB_ROOT), name="assets")


@app.get("/")
def web_index():
    index = WEB_ROOT / "index.html"
    if not index.exists():
        raise HTTPException(404, "Web 管理后台尚未构建")
    return FileResponse(index)


@app.api_route("/api/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
def api_missing(full_path: str):
    """未知 API 对所有方法统一 404，避免被 SPA 的 GET 兜底误报 Method Not Allowed。"""
    raise HTTPException(404, "API 不存在")


@app.get("/{path:path}")
def web_fallback(path: str):
    # 仅处理非 API 的前端路由；API 已由具体路由或 api_missing 处理
    if path.startswith("api/"):
        raise HTTPException(404, "API 不存在")
    index = WEB_ROOT / "index.html"
    if index.exists():
        return FileResponse(index)
    raise HTTPException(404)
