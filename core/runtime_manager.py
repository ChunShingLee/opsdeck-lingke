"""脱离 PyQt 的多账号客服运行管理器，供 API、Web、SwiftUI 共用。"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

from Channel.pinduoduo.pdd_channel import PDDChannel
from config import config
from database import db_manager
from database.operations_service import operations_service
from utils.logger_loguru import get_logger

logger = get_logger("RuntimeManager")


class RuntimeReadinessError(RuntimeError):
    """自动回复运行条件不满足。"""

    def __init__(self, issues: list[str]):
        self.issues = tuple(issues)
        super().__init__("；".join(issues))


@dataclass
class RuntimeHandle:
    key: str
    shop_id: str
    user_id: str
    username: str
    state: str = "starting"
    error: Optional[str] = None
    started_at: datetime = field(default_factory=datetime.now)
    thread: Optional[threading.Thread] = None
    loop: Optional[asyncio.AbstractEventLoop] = None
    channel: Optional[PDDChannel] = None


class RuntimeManager:
    def __init__(self):
        self._handles: Dict[str, RuntimeHandle] = {}
        self._lock = threading.RLock()

    @staticmethod
    def key(shop_id: str, user_id: str) -> str:
        return f"{shop_id}:{user_id}"

    @staticmethod
    def _has_usable_cookies(account: Dict) -> bool:
        raw = account.get("cookies")
        if isinstance(raw, dict):
            return bool(raw)
        if not isinstance(raw, str) or not raw.strip():
            return False
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return False
        return isinstance(parsed, dict) and bool(parsed)

    def readiness(self, account: Optional[Dict] = None) -> Dict:
        """执行无网络副作用的启动前检查。

        Cookie 的在线有效性仍由拼多多 getToken 接口在连接阶段确认；这里先阻止
        明显缺失或损坏的本地 Cookie，避免在 AI/知识库未就绪时接入真实消息。
        """
        issues: list[str] = []

        if not str(config.get("llm.api_key", "") or "").strip():
            issues.append("LLM API Key 未配置")
        if not str(config.get("llm.model_name", "") or "").strip():
            issues.append("LLM 模型名称未配置")

        obsidian_enabled = bool(config.get("obsidian.enabled", True))
        vault_raw = str(config.get("obsidian.vault_path", "") or "").strip()
        root_raw = str(config.get("obsidian.root", "PDD客服") or "PDD客服").strip()
        if not obsidian_enabled:
            issues.append("Obsidian 知识库未启用")
        elif not vault_raw:
            issues.append("Obsidian Vault 路径未配置")
        else:
            vault = Path(vault_raw).expanduser()
            root = Path(root_raw)
            if not vault.is_absolute() or not vault.exists() or not vault.is_dir():
                issues.append("Obsidian Vault 路径无效")
            elif not os.access(vault, os.R_OK):
                issues.append("Obsidian Vault 不可读取")
            elif root.is_absolute() or ".." in root.parts:
                issues.append("Obsidian 根目录配置无效")
            else:
                knowledge_root = vault / root
                if not knowledge_root.exists() or not knowledge_root.is_dir():
                    issues.append("Obsidian 客服知识根目录不存在")

        if account is not None:
            if account.get("credential_storage") == "macos-keychain" and not account.get("credentials_available", False):
                issues.append("拼多多账号 Keychain 凭据不可用，请解锁钥匙串或重新添加账号")
            elif not self._has_usable_cookies(account):
                issues.append("拼多多账号 Cookie 缺失或格式无效，请重新验证账号")

        return {"ready": not issues, "issues": issues}

    def start(self, shop_id: str, user_id: str) -> Dict:
        shop_id = str(shop_id)
        user_id = str(user_id)
        account = db_manager.get_account("pinduoduo", shop_id, user_id)
        if not account:
            raise ValueError("账号不存在或不属于该店铺")

        key = self.key(shop_id, user_id)
        with self._lock:
            existing = self._handles.get(key)
            if existing and existing.thread and existing.thread.is_alive():
                return self._public(existing)

        readiness = self.readiness(account)
        if not readiness["ready"]:
            error = "；".join(readiness["issues"])
            handle = RuntimeHandle(
                key=key,
                shop_id=shop_id,
                user_id=user_id,
                username=account.get("username") or user_id,
                state="error",
                error=error,
            )
            with self._lock:
                self._handles[key] = handle
            operations_service.create_alert(
                "runtime_readiness",
                "自动回复启动被阻止",
                error,
                shop_id=shop_id,
                severity="error",
            )
            raise RuntimeReadinessError(readiness["issues"])

        handle = RuntimeHandle(
            key=key,
            shop_id=shop_id,
            user_id=user_id,
            username=account.get("username") or user_id,
        )
        with self._lock:
            self._handles[key] = handle

        def runner():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            channel = PDDChannel()
            handle.loop = loop
            handle.channel = channel

            def success():
                handle.state = "running"
                handle.error = None

            def failed(error):
                handle.state = "error"
                handle.error = str(error)
                operations_service.create_alert(
                    "connection",
                    "客服运行引擎启动失败",
                    str(error),
                    shop_id=handle.shop_id,
                    severity="error",
                )

            try:
                task = loop.create_task(channel.start_account(handle.shop_id, handle.user_id, success, failed))

                def finished(done_task):
                    try:
                        result = done_task.result()
                    except asyncio.CancelledError:
                        if handle.state not in ("stopping", "stopped"):
                            handle.state = "stopped"
                    except Exception as exc:
                        failed(exc)
                    else:
                        if result not in ("stopped", None):
                            failed(result)
                        elif handle.state not in ("error", "stopping", "stopped"):
                            handle.state = "stopped"
                    finally:
                        if loop.is_running():
                            loop.call_soon_threadsafe(loop.stop)

                task.add_done_callback(finished)
                loop.run_forever()
            except Exception as exc:
                handle.state = "error"
                handle.error = str(exc)
                logger.exception(f"运行引擎异常 {key}: {exc}")
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                finally:
                    loop.close()
                if handle.state != "error":
                    handle.state = "stopped"

        thread = threading.Thread(target=runner, name=f"pdd-runtime-{key}", daemon=True)
        handle.thread = thread
        thread.start()
        return self._public(handle)

    def stop(self, shop_id: str, user_id: str) -> Dict:
        key = self.key(str(shop_id), str(user_id))
        with self._lock:
            handle = self._handles.get(key)
        if not handle:
            return {"key": key, "shop_id": str(shop_id), "user_id": str(user_id), "username": "", "state": "stopped", "error": None, "started_at": None}
        handle.state = "stopping"
        if handle.channel:
            handle.channel.request_stop()
        if handle.loop and handle.loop.is_running():
            handle.loop.call_soon_threadsafe(handle.loop.stop)
        if handle.thread and handle.thread.is_alive():
            handle.thread.join(timeout=5)
        handle.state = "stopped"
        handle.error = None
        return self._public(handle)

    def start_all(self, allowed_shop_ids=None) -> list[Dict]:
        results = []
        for account in db_manager.get_all_accounts_with_details() or []:
            sid = str(account.get("shop_id"))
            uid = str(account.get("user_id"))
            if allowed_shop_ids is not None and sid not in allowed_shop_ids:
                continue
            try:
                results.append(self.start(sid, uid))
            except Exception as exc:
                with self._lock:
                    handle = self._handles.get(self.key(sid, uid))
                if handle:
                    results.append(self._public(handle))
                else:
                    results.append({
                        "key": self.key(sid, uid),
                        "shop_id": sid,
                        "user_id": uid,
                        "username": account.get("username") or uid,
                        "state": "error",
                        "error": str(exc),
                        "started_at": datetime.now().isoformat(),
                    })
        return results

    def stop_all(self, allowed_shop_ids=None) -> list[Dict]:
        with self._lock:
            handles = list(self._handles.values())
        return [
            self.stop(handle.shop_id, handle.user_id)
            for handle in handles
            if allowed_shop_ids is None or handle.shop_id in allowed_shop_ids
        ]

    def status(self, allowed_shop_ids=None) -> list[Dict]:
        with self._lock:
            handles = list(self._handles.values())
        return [
            self._public(handle)
            for handle in handles
            if allowed_shop_ids is None or handle.shop_id in allowed_shop_ids
        ]

    @staticmethod
    def _public(handle: RuntimeHandle) -> Dict:
        return {
            "key": handle.key,
            "shop_id": handle.shop_id,
            "user_id": handle.user_id,
            "username": handle.username,
            "state": handle.state,
            "error": handle.error,
            "started_at": handle.started_at.isoformat(),
        }


runtime_manager = RuntimeManager()
