"""Feishu/Lark custom bot notifications for ops automation.

Outbound-only: daily report digests and critical operational alerts.
Never auto-submits platform refunds/tickets. Fail-closed on any error.
Webhook URL and secret are treated as secrets and must not be logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from utils.logger_loguru import get_logger

logger = get_logger("FeishuNotify")

SEVERITY_RANK = {"info": 10, "warning": 20, "error": 30, "critical": 40}
DEFAULT_MIN_SEVERITY = "warning"
MAX_TEXT_CHARS = 3500


def _normalize_severity(value: Any) -> str:
    text = str(value or "warning").strip().lower()
    if text not in SEVERITY_RANK:
        return "warning"
    return text


def severity_meets_threshold(severity: Any, minimum: Any) -> bool:
    return SEVERITY_RANK[_normalize_severity(severity)] >= SEVERITY_RANK[
        _normalize_severity(minimum or DEFAULT_MIN_SEVERITY)
    ]


def validate_feishu_webhook_url(value: Any) -> str:
    """Accept only https Feishu/Lark open webhook URLs without embedded credentials."""
    endpoint = str(value or "").strip()
    if not endpoint:
        return ""
    parsed = urlparse(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("飞书 Webhook 必须是 https URL")
    if parsed.username or parsed.password:
        raise ValueError("飞书 Webhook 不能包含用户名或密码")
    host = (parsed.hostname or "").lower()
    allowed_hosts = {
        "open.feishu.cn",
        "www.feishu.cn",
        "open.larksuite.com",
        "open.larkoffice.com",
    }
    if host not in allowed_hosts and not host.endswith(".feishu.cn") and not host.endswith(
        ".larksuite.com"
    ):
        raise ValueError("飞书 Webhook 主机不受支持")
    if "/open-apis/bot/v2/hook/" not in parsed.path:
        raise ValueError("飞书 Webhook 路径无效，应包含 /open-apis/bot/v2/hook/")
    return endpoint.rstrip("/")


def _sign_payload(secret: str) -> Dict[str, str]:
    timestamp = str(int(time.time()))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return {"timestamp": timestamp, "sign": base64.b64encode(digest).decode("utf-8")}


def _truncate(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 20)].rstrip() + "\n…(已截断)"


def notification_config(config_obj: Any) -> Dict[str, Any]:
    """Read notification settings from the shared config object."""
    enabled = bool(config_obj.get("notifications.feishu_enabled", False))
    webhook = str(config_obj.get("notifications.feishu_webhook_url", "") or "").strip()
    secret = str(config_obj.get("notifications.feishu_secret", "") or "").strip()
    return {
        "feishu_enabled": enabled,
        "feishu_webhook_url": webhook,
        "feishu_secret": secret,
        "feishu_webhook_configured": bool(webhook),
        "feishu_secret_configured": bool(secret),
        "notify_daily_report": bool(config_obj.get("notifications.notify_daily_report", True)),
        "notify_alerts": bool(config_obj.get("notifications.notify_alerts", True)),
        "alert_min_severity": _normalize_severity(
            config_obj.get("notifications.alert_min_severity", DEFAULT_MIN_SEVERITY)
        ),
        "ready": bool(enabled and webhook),
    }


def public_notification_settings(config_obj: Any) -> Dict[str, Any]:
    """Safe settings payload: never leak webhook URL or secret."""
    cfg = notification_config(config_obj)
    return {
        "feishu_enabled": cfg["feishu_enabled"],
        "feishu_webhook_configured": cfg["feishu_webhook_configured"],
        "feishu_secret_configured": cfg["feishu_secret_configured"],
        "notify_daily_report": cfg["notify_daily_report"],
        "notify_alerts": cfg["notify_alerts"],
        "alert_min_severity": cfg["alert_min_severity"],
        "ready": cfg["ready"],
    }


def send_feishu_text(
    *,
    webhook_url: str,
    text: str,
    secret: str = "",
    timeout: float = 8.0,
) -> Dict[str, Any]:
    """POST a text message to a Feishu custom bot webhook."""
    url = validate_feishu_webhook_url(webhook_url)
    if not url:
        return {"ok": False, "skipped": True, "reason": "webhook_empty"}
    body: Dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": _truncate(text)},
    }
    if secret:
        body.update(_sign_payload(secret))
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw else {}
            except Exception:
                data = {"raw": raw[:500]}
            code = data.get("code", data.get("StatusCode", 0))
            if code not in (0, "0", None):
                return {
                    "ok": False,
                    "status": getattr(response, "status", None),
                    "error": str(data.get("msg") or data.get("StatusMessage") or data)[:500],
                }
            return {"ok": True, "status": getattr(response, "status", 200), "response": data}
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            detail = str(exc)
        return {"ok": False, "status": exc.code, "error": detail or str(exc)}
    except URLError as exc:
        return {"ok": False, "error": str(exc.reason if hasattr(exc, "reason") else exc)}
    except Exception as exc:  # pragma: no cover - defensive
        return {"ok": False, "error": str(exc)}


def maybe_send_configured_text(config_obj: Any, text: str) -> Dict[str, Any]:
    cfg = notification_config(config_obj)
    if not cfg["ready"]:
        return {"ok": False, "skipped": True, "reason": "not_ready"}
    try:
        result = send_feishu_text(
            webhook_url=cfg["feishu_webhook_url"],
            text=text,
            secret=cfg["feishu_secret"],
        )
        if not result.get("ok") and not result.get("skipped"):
            logger.warning(f"飞书通知失败: {result.get('error') or result}")
        return result
    except Exception as exc:
        logger.warning(f"飞书通知异常: {exc}")
        return {"ok": False, "error": str(exc)}


def format_daily_report_text(report: Dict[str, Any]) -> str:
    title = str(report.get("title") or "拼多多客服运营日报")
    content = str(report.get("content") or report.get("content_markdown") or "").strip()
    path = report.get("output_path")
    lines = [
        "【拼多多运营平台 · 日报】",
        title,
    ]
    if path:
        lines.append(f"Obsidian: {path}")
    if content:
        # Prefer the first ~sections without dumping huge tables if needed
        lines.append("")
        lines.append(content)
    else:
        lines.append("（无正文内容）")
    return "\n".join(lines)


def format_alert_text(
    *,
    title: str,
    detail: str = "",
    severity: str = "warning",
    alert_type: str = "",
    shop_id: Optional[str] = None,
) -> str:
    lines = [
        "【拼多多运营平台 · 告警】",
        f"级别: {_normalize_severity(severity)}",
    ]
    if alert_type:
        lines.append(f"类型: {alert_type}")
    if shop_id:
        lines.append(f"店铺: {shop_id}")
    lines.append(f"标题: {title}")
    if detail:
        lines.append(f"详情: {detail}")
    lines.append("请打开本机运营客户端（概览/告警中心）处理；系统不会自动提交平台售后。")
    return "\n".join(lines)


def maybe_notify_daily_report(config_obj: Any, report: Dict[str, Any]) -> Dict[str, Any]:
    cfg = notification_config(config_obj)
    if not cfg["ready"] or not cfg["notify_daily_report"]:
        return {"ok": False, "skipped": True, "reason": "disabled"}
    return maybe_send_configured_text(config_obj, format_daily_report_text(report or {}))


def maybe_notify_alert(
    config_obj: Any,
    *,
    title: str,
    detail: str = "",
    severity: str = "warning",
    alert_type: str = "",
    shop_id: Optional[str] = None,
) -> Dict[str, Any]:
    cfg = notification_config(config_obj)
    if not cfg["ready"] or not cfg["notify_alerts"]:
        return {"ok": False, "skipped": True, "reason": "disabled"}
    if not severity_meets_threshold(severity, cfg["alert_min_severity"]):
        return {"ok": False, "skipped": True, "reason": "below_threshold"}
    return maybe_send_configured_text(
        config_obj,
        format_alert_text(
            title=title,
            detail=detail,
            severity=severity,
            alert_type=alert_type,
            shop_id=shop_id,
        ),
    )


def send_test_message(config_obj: Any, *, override_webhook: str = "", override_secret: str = "") -> Dict[str, Any]:
    cfg = notification_config(config_obj)
    webhook = str(override_webhook or cfg["feishu_webhook_url"] or "").strip()
    secret = str(override_secret if override_secret is not None and override_webhook else cfg["feishu_secret"])
    if override_webhook:
        secret = str(override_secret or "")
    if not webhook:
        return {"ok": False, "error": "尚未配置飞书 Webhook"}
    text = (
        "【拼多多运营平台 · 测试通知】\n"
        "飞书入口连通正常。\n"
        "后续可推送：每日运营日报摘要、关键告警（默认 warning 及以上）。\n"
        "工作台仍不会自动提交平台售后/工单。"
    )
    return send_feishu_text(webhook_url=webhook, text=text, secret=secret)
