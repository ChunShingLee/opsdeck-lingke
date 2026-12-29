"""System status, settings, and notification administration routes."""

from __future__ import annotations

from fastapi import APIRouter

from server.dependencies import *

router = APIRouter()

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
        "business_data_auto_sync_enabled": bool(config.get("business_data.auto_sync_enabled", True)),
        "business_data_sync_interval_minutes": int(config.get("business_data.sync_interval_minutes", 15) or 15),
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


@router.get("/api/system/status")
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
        "business_data_auto_sync_enabled": bool(config.get("business_data.auto_sync_enabled", True)),
        "business_data_sync_interval_minutes": int(config.get("business_data.sync_interval_minutes", 15) or 15),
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
            "business_data": {
                "enabled": bool(config.get("business_data.auto_sync_enabled", True)),
                "interval_minutes": int(config.get("business_data.sync_interval_minutes", 15) or 15),
            },
        },
        "runtime_ready": readiness["ready"],
        "runtime_blockers": readiness["issues"],
        "multi_shop": build_multi_shop_ops_policy(user),
    }


@router.get("/api/settings")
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
        "business_data": {
            "auto_sync_enabled": bool(config.get("business_data.auto_sync_enabled", True)),
            "sync_interval_minutes": int(config.get("business_data.sync_interval_minutes", 15) or 15),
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
        "vision": {
            "enabled": bool(config.get("vision.enabled", False)),
            "model_name": str(config.get("vision.model_name", "") or ""),
            "api_base": str(config.get("vision.api_base", "") or ""),
            "api_key_configured": bool(
                str(config.get("vision.api_key", "") or "").strip()
            ),
            "timeout_seconds": int(config.get("vision.timeout_seconds", 25) or 25),
            "download_timeout_seconds": int(
                config.get("vision.download_timeout_seconds", 15) or 15
            ),
            "max_bytes": int(config.get("vision.max_bytes", 8 * 1024 * 1024) or 8 * 1024 * 1024),
            "classify_prompt": str(config.get("vision.classify_prompt", "") or ""),
        },
    }


class FeishuTestBody(BaseModel):
    webhook_url: Optional[str] = None
    secret: Optional[str] = None


@router.post("/api/notifications/feishu/test")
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


@router.patch("/api/settings")
def update_settings(body: SettingsPatch, request: Request, user=Depends(require("settings.manage"))):
    data = body.model_dump(exclude_unset=True)
    key_map = {
        "llm_model_name": "llm.model_name", "llm_api_base": "llm.api_base", "llm_api_key": "llm.api_key",
        "obsidian_enabled": "obsidian.enabled", "obsidian_vault_path": "obsidian.vault_path", "obsidian_root": "obsidian.root",
        "auto_start_all": "automation.auto_start_all",
        "auto_diagnosis_enabled": "automation.auto_diagnosis_enabled",
        "auto_diagnosis_time": "automation.auto_diagnosis_time",
        "business_data_auto_sync_enabled": "business_data.auto_sync_enabled",
        "business_data_sync_interval_minutes": "business_data.sync_interval_minutes",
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
        "vision_enabled": "vision.enabled", "vision_model_name": "vision.model_name",
        "vision_api_base": "vision.api_base", "vision_api_key": "vision.api_key",
        "vision_timeout_seconds": "vision.timeout_seconds",
        "vision_download_timeout_seconds": "vision.download_timeout_seconds",
        "vision_max_bytes": "vision.max_bytes",
        "vision_classify_prompt": "vision.classify_prompt",
    }
    if "daily_report_time" in data:
        import re
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(data["daily_report_time"])):
            raise HTTPException(400, "日报时间格式必须为 HH:MM")
    if "auto_diagnosis_time" in data:
        import re
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(data["auto_diagnosis_time"])):
            raise HTTPException(400, "自动诊断时间格式必须为 HH:MM")
    if "business_data_sync_interval_minutes" in data:
        try:
            interval = int(data["business_data_sync_interval_minutes"])
        except (TypeError, ValueError):
            raise HTTPException(400, "经营数据抓取间隔必须是整数")
        if interval < 5 or interval > 1440:
            raise HTTPException(400, "经营数据抓取间隔须在 5~1440 分钟之间")
        data["business_data_sync_interval_minutes"] = interval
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
    if "vision_api_base" in data:
        try:
            data["vision_api_base"] = validate_http_endpoint(data["vision_api_base"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    for float_field in ("vision_timeout_seconds", "vision_download_timeout_seconds"):
        if float_field in data and data[float_field] is not None:
            try:
                val = float(data[float_field])
            except (TypeError, ValueError):
                raise HTTPException(400, f"{float_field} 必须是数字")
            if val < 1 or val > 300:
                raise HTTPException(400, f"{float_field} 须在 1~300 秒之间")
            data[float_field] = val
    if "vision_max_bytes" in data and data["vision_max_bytes"] is not None:
        try:
            mb = int(data["vision_max_bytes"])
        except (TypeError, ValueError):
            raise HTTPException(400, "vision_max_bytes 必须是整数")
        if mb < 1024 or mb > 50 * 1024 * 1024:
            raise HTTPException(400, "vision_max_bytes 须在 1024~52428800 字节之间")
        data["vision_max_bytes"] = mb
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
        if field in {"llm_api_key", "hermes_api_key", "feishu_secret", "vision_api_key"} and not value:
            continue
        if field == "feishu_webhook_url" and value is None:
            continue
        config.set(key_map[field], value, save=False)
    config.save()
    if any(key.startswith("vision_") for key in data):
        # 视觉配置变更后重建 OpenAI 客户端，保证 api_base / api_key / 超时立即生效
        try:
            from Message.handlers.vision_handler import vision_handler as _vision_handler

            _vision_handler.reset_client()
        except Exception:
            pass
    if target_obsidian_enabled:
        configured_obsidian_bridge()
    audit(request, user, "update", "settings", detail={
        k: (
            "[REDACTED]"
            if k in {"llm_api_key", "hermes_api_key", "feishu_secret", "feishu_webhook_url", "vision_api_key"}
            else v
        )
        for k, v in data.items()
    })
    return settings(user)
