"""视觉模型路由：图片/视频消息分流（检测层）。

职责（与处置层解耦，处置由 ai_handler 调用）：
1. 从 Context 提取用于视觉识别的图片 URL（IMAGE 取 image_url/content；
   VIDEO 取封面帧 preview.url，因为视频本身不做识别）。
2. 下载图片 → base64 data URL（校验 content-type / 大小上限 / 超时）。
3. 调用视觉模型（config.vision），用 classify_prompt 判断「纯表情/贴图」还是
   「有咨询意图（商品/破损/聊天截图/快递单等）」，返回分类 + 简体中文描述。
4. 识别失败（链接失效、超时、格式不支持、模型不可用）→ 返回 failed 结果，
   由 ai_handler 引导买家用文字描述问题（不再返回"看不清图片"模板话术），
   并调用 record_failure 写 audit_logs 供后续排查。

纯函数设计：VisionResult.to_query() 把识别结果拼成传给主模型的用户消息；
record_failure() 与 media_routing_stats() 是唯一的 DB 触点。
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import httpx

from bridge.context import Context, ContextType
from utils.logger_loguru import get_logger

logger = get_logger("vision_handler")

# audit_logs.action / resource_type
VISION_ACTION_FAILED = "vision_failed"
VISION_ACTION_SUCCESS = "vision_success"
VISION_RESOURCE_TYPE = "media_message"

MEDIA_TYPE_IMAGE = "image"
MEDIA_TYPE_VIDEO = "video"

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_HTTP_PREFIX = ("http://", "https://")


@dataclass(frozen=True)
class VisionResult:
    """一次视觉识别结果（status: success | failed）。"""

    status: str
    media_type: str = MEDIA_TYPE_IMAGE
    is_pure_emotion: bool = False
    description: str = ""
    reason: str = ""      # 失败原因（链接失效/超时/大小超限/格式不支持/模型不可用/未配置）
    image_url: str = ""   # 实际用于识别的图片 URL（审计用）
    raw_text: str = ""    # 模型原始返回（审计用）

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    def to_query(self) -> str:
        """把视觉结果拼成传给主模型的用户消息（绝不包含内部指令/模型信息）。"""
        if self.failed:
            return (
                "[买家发送了图片/视频，但内容暂时无法识别。"
                "请直接引导买家改用文字描述想咨询的问题（商品、发货、售后等），"
                "并自然说明暂时无法直接查看内容。]"
            )
        if self.is_pure_emotion:
            return "[买家发送了纯表情/贴图图片（无商品、文字、破损、单据等咨询意图）]"
        return f"[买家发送了图片，视觉识别结果：{self.description}]"

    def to_audit_dict(self) -> Dict[str, Any]:
        return {
            "media_type": self.media_type,
            "status": self.status,
            "is_pure_emotion": self.is_pure_emotion,
            "description": self.description,
            "reason": self.reason,
            "image_url": self.image_url,
            "raw_text": self.raw_text,
        }


class VisionHandler:
    """图片/视频识别门面。所有方法均可被测试替换（下载 / 模型调用独立可 mock）。"""

    def __init__(self) -> None:
        self._openai_client = None

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    def config(self) -> Dict[str, Any]:
        try:
            from config import get_config

            cfg = dict(get_config("vision") or {})
        except Exception:
            cfg = {}
        return cfg

    def enabled(self) -> bool:
        return bool(self.config().get("enabled"))

    def timeout_seconds(self) -> float:
        return max(1.0, float(self.config().get("timeout_seconds") or 25.0))

    def download_timeout_seconds(self) -> float:
        return max(1.0, float(self.config().get("download_timeout_seconds") or 15.0))

    def max_bytes(self) -> int:
        return max(1024, int(self.config().get("max_bytes") or 8 * 1024 * 1024))

    def reset_client(self) -> None:
        """清除缓存的 OpenAI 客户端，使 api_base / api_key / 超时配置变更立即生效。

        设置页保存视觉配置后调用；不重启服务也会用新端点重建客户端。
        """
        self._openai_client = None

    # ------------------------------------------------------------------
    # 媒体 URL 提取
    # ------------------------------------------------------------------
    def extract_media_url(self, context: Context) -> Tuple[Optional[str], str]:
        """从 Context 提取用于视觉识别的图片 URL 与媒体类型。

        优先级：raw_data.message.info（IMAGE: image_url；VIDEO: preview.url）
        → context.content（IMAGE 时是 URL 字符串）。
        返回 (None, media_type) 表示拿不到可用图片。
        """
        if context.type == ContextType.VIDEO:
            media_type = MEDIA_TYPE_VIDEO
        else:
            media_type = MEDIA_TYPE_IMAGE

        raw = getattr(context.kwargs, "raw_data", None)
        if isinstance(raw, dict):
            message = raw.get("message")
            if isinstance(message, dict):
                info = message.get("info")
                if isinstance(info, dict):
                    if media_type == MEDIA_TYPE_VIDEO:
                        preview = info.get("preview")
                        if isinstance(preview, dict) and preview.get("url"):
                            return str(preview["url"]), media_type
                    else:
                        if info.get("image_url"):
                            return str(info["image_url"]), media_type

        content = getattr(context, "content", None)
        if content and str(content).startswith(_HTTP_PREFIX):
            return str(content), media_type
        return None, media_type

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    async def analyze(
        self,
        context: Context,
        remaining_budget: Optional[float] = None,
    ) -> VisionResult:
        """对 IMAGE/VIDEO 上下文做视觉识别；任何异常都收敛为 failed 结果。"""
        media_type = (
            MEDIA_TYPE_VIDEO if context.type == ContextType.VIDEO else MEDIA_TYPE_IMAGE
        )
        url, media_type = self.extract_media_url(context)
        if not url:
            return VisionResult(
                status="failed",
                media_type=media_type,
                reason="no_media_url",
                image_url=str(getattr(context, "content", "") or "")[:200],
            )
        if not self.enabled():
            return VisionResult(
                status="failed",
                media_type=media_type,
                reason="vision_disabled",
                image_url=url,
            )

        vision_timeout = self.timeout_seconds()
        if remaining_budget is not None:
            # 给主模型留出至少 15s 生成回复的预算；预算不足则跳过识别。
            allowed = remaining_budget - 15.0
            if allowed <= 2.0:
                return VisionResult(
                    status="failed",
                    media_type=media_type,
                    reason="budget_too_low",
                    image_url=url,
                )
            vision_timeout = min(vision_timeout, allowed)

        try:
            result = await asyncio.wait_for(
                self._analyze_within(url, media_type),
                timeout=vision_timeout,
            )
            return result
        except asyncio.TimeoutError:
            return VisionResult(
                status="failed",
                media_type=media_type,
                reason="timeout",
                image_url=url,
            )
        except Exception as exc:
            logger.warning(f"视觉识别异常: {type(exc).__name__}: {exc}")
            return VisionResult(
                status="failed",
                media_type=media_type,
                reason="vision_error",
                image_url=url,
                raw_text=str(exc)[:500],
            )

    async def _analyze_within(self, url: str, media_type: str) -> VisionResult:
        raw, mime = await self._download(url)
        data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        raw_text = await asyncio.to_thread(self._call_vision, data_url)
        payload = self._parse_json(raw_text)
        is_pure = bool(payload.get("is_pure_emotion"))
        description = str(payload.get("description") or "").strip()
        return VisionResult(
            status="success",
            media_type=media_type,
            is_pure_emotion=is_pure,
            description=description[:2000],
            image_url=url,
            raw_text=raw_text[:4000],
        )

    # ------------------------------------------------------------------
    # 下载
    # ------------------------------------------------------------------
    async def _download(self, url: str) -> Tuple[bytes, str]:
        """下载图片字节并返回 (bytes, mime)；超限/非图片/失败抛异常。"""
        cfg = self.config()
        max_bytes = self.max_bytes()
        timeout = self.download_timeout_seconds()
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                response = await client.get(url, headers=headers)
        except Exception as exc:
            raise VisionDownloadError(f"download_failed: {type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise VisionDownloadError(f"http_{response.status_code}")
        content_type = str(response.headers.get("content-type") or "").lower()
        if content_type and not content_type.startswith("image/"):
            raise VisionDownloadError(f"not_image_content_type: {content_type}")
        raw = response.content
        if not raw:
            raise VisionDownloadError("empty_body")
        if len(raw) > max_bytes:
            raise VisionDownloadError(
                f"too_large:{len(raw)}>max:{max_bytes} (cfg={cfg.get('max_bytes')})"
            )
        mime = content_type.split(";")[0] or "image/jpeg"
        return raw, mime

    # ------------------------------------------------------------------
    # 视觉模型调用
    # ------------------------------------------------------------------
    def _call_vision(self, data_url: str) -> str:
        """同步调用视觉模型，返回模型 content（不含 reasoning）。"""
        from openai import OpenAI

        cfg = self.config()
        model_name = str(cfg.get("model_name") or "").strip()
        api_key = str(cfg.get("api_key") or "").strip()
        api_base = str(cfg.get("api_base") or "").strip() or None
        classify_prompt = str(cfg.get("classify_prompt") or "").strip()
        if not model_name or not api_key:
            raise VisionDownloadError("vision_not_configured")
        if not classify_prompt:
            classify_prompt = (
                "请分析这张买家发来的图片，判断是否属于纯表情/贴图/动图"
                "（无商品、文字、破损、聊天记录、快递单等咨询意图），"
                "并简要客观描述图片内容。只输出 JSON："
                '{"is_pure_emotion": true或false, "description": "简体中文描述"}。'
            )

        if self._openai_client is None:
            self._openai_client = OpenAI(
                api_key=api_key, base_url=api_base, timeout=self.timeout_seconds() + 5.0
            )
        response = self._openai_client.chat.completions.create(
            model=model_name,
            messages=[
                {"role": "system", "content": classify_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "请识别这张图片内容。"},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            temperature=0.1,
        )
        try:
            message = response.choices[0].message
        except (IndexError, AttributeError) as exc:
            raise VisionDownloadError(f"empty_vision_response: {exc}") from exc
        content = getattr(message, "content", None)
        if not content or not isinstance(content, str) or not content.strip():
            raise VisionDownloadError("empty_vision_content")
        return content.strip()

    @staticmethod
    def _parse_json(raw_text: str) -> Dict[str, Any]:
        text = _JSON_FENCE_RE.sub("", raw_text or "").strip()
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            # 容错：模型可能输出"```json\n{...}\n```"之外的前后噪声，提取首个花括号块
            match = re.search(r"\{.*\}", text, re.DOTALL)
            if not match:
                return {}
            try:
                payload = json.loads(match.group(0))
            except json.JSONDecodeError:
                return {}
        return payload if isinstance(payload, dict) else {}

    # ------------------------------------------------------------------
    # 处置：识别失败审计
    # ------------------------------------------------------------------
    def record_result(self, context: Context, result: VisionResult) -> None:
        """把视觉识别结果（成功/失败）写入 audit_logs，供分布统计与排查（异常不影响主流程）。"""
        kwargs = getattr(context, "kwargs", None)
        shop_id = str(getattr(kwargs, "shop_id", "") or "") or None
        msg_id = str(getattr(kwargs, "msg_id", "") or "") or None
        detail = result.to_audit_dict()
        detail.update({"resource_id": msg_id, "shop_id": shop_id})
        action = VISION_ACTION_FAILED if result.failed else VISION_ACTION_SUCCESS
        try:
            from database import db_manager
            from database.models import AuditLog

            with db_manager.session_scope() as session:
                session.add(
                    AuditLog(
                        user_id=None,
                        username="system",
                        action=action,
                        resource_type=VISION_RESOURCE_TYPE,
                        resource_id=msg_id,
                        shop_raw_id=shop_id,
                        detail=json.dumps(detail, ensure_ascii=False, default=str),
                    )
                )
        except Exception as exc:
            logger.warning(f"写入视觉识别审计日志失败: {exc}")

    def record_failure(self, context: Context, result: VisionResult) -> None:
        """兼容命名：仅记录失败（成功时直接忽略）。"""
        if result.failed:
            self.record_result(context, result)


class VisionDownloadError(RuntimeError):
    """图片下载 / 模型调用失败（原因写入 reason 供审计）。"""


# 模块级单例
vision_handler = VisionHandler()


def media_routing_stats(session) -> Dict[str, Any]:
    """统计近期图片/视频消息的识别成功/失败/未处理分布（改造前后对比基准）。

    口径：
    - 识别成功：message_records 中 handler='ai' 且 outbound_content 含「视觉识别」；
    - 识别失败：audit_logs 中 action='vision_failed' 对应 resource_id 的消息；
    - 未处理/未路由：其余 IMAGE/VIDEO 消息。
    """
    from database.models import AuditLog, MessageRecord

    rows = (
        session.query(MessageRecord)
        .filter(MessageRecord.message_type.in_([MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO]))
        .all()
    )
    audits = (
        session.query(AuditLog)
        .filter(AuditLog.action.in_([VISION_ACTION_SUCCESS, VISION_ACTION_FAILED]))
        .all()
    )
    success_ids: set = set()
    failed_ids: set = set()
    for r in audits:
        rid = str(r.resource_id or "")
        if not rid:
            continue
        (success_ids if r.action == VISION_ACTION_SUCCESS else failed_ids).add(rid)
    total = len(rows)
    success = 0
    failed = 0
    unrouted = 0
    for row in rows:
        key = str(row.source_message_id or row.id or "")
        if key in failed_ids or (row.error_message or "").startswith("vision"):
            failed += 1
        elif key in success_ids:
            success += 1
        else:
            unrouted += 1
    return {
        "total": total,
        "success": success,
        "failed": failed,
        "unrouted": unrouted,
        "success_rate": round(success / total * 100, 2) if total else 0.0,
        "failed_rate": round(failed / total * 100, 2) if total else 0.0,
        "unrouted_rate": round(unrouted / total * 100, 2) if total else 0.0,
    }


__all__ = [
    "MEDIA_TYPE_IMAGE",
    "MEDIA_TYPE_VIDEO",
    "VISION_ACTION_FAILED",
    "VISION_ACTION_SUCCESS",
    "VisionDownloadError",
    "VisionHandler",
    "VisionResult",
    "media_routing_stats",
    "vision_handler",
]
