"""Unified client for the local operations API used by PyQt.

The Web and SwiftUI clients already authenticate through FastAPI.  PyQt must use the
same session, RBAC and shop-scope boundary instead of reading privileged business
records directly from SQLite.  This module intentionally contains no Qt dependency so
it can be covered by normal unit tests and reused by CLI/UI code.
"""
from __future__ import annotations

import os
import platform
import threading
from queue import Empty, Queue
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Mapping, Optional
from urllib.parse import quote

import requests


DEFAULT_API_BASE_URL = "http://127.0.0.1:18765"
SESSION_KEYCHAIN_SERVICE = "com.pdd.operations.pyqt.session.v1"


class OperationsAPIError(RuntimeError):
    """Operator-facing API failure without leaking request credentials."""

    def __init__(self, message: str, *, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class _SessionTokenStore:
    """Best-effort macOS Keychain storage for the PyQt bearer token.

    A dedicated service is used because the native Swift client stores a raw token,
    while this Python implementation is independently versioned.  No token is ever
    written to config.json, SQLite, logs or process arguments.
    """

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self._available = platform.system() == "Darwin"
        self._lock = threading.RLock()
        self._security = None
        self._nsdata = None
        if self._available:
            try:
                import Security  # type: ignore
                from Foundation import NSData  # type: ignore

                self._security = Security
                self._nsdata = NSData
            except Exception:
                self._available = False

    @property
    def account(self) -> str:
        # The URL itself contains no secret and keeps sessions isolated per API target.
        return f"api-token:{self.base_url}"

    def _base_query(self) -> Dict[Any, Any]:
        sec = self._security
        return {
            sec.kSecClass: sec.kSecClassGenericPassword,
            sec.kSecAttrService: SESSION_KEYCHAIN_SERVICE,
            sec.kSecAttrAccount: self.account,
        }

    def save(self, token: str) -> None:
        if not self._available or not token:
            return
        sec = self._security
        raw = token.encode("utf-8")
        data = self._nsdata.dataWithBytes_length_(raw, len(raw))
        base = self._base_query()
        with self._lock:
            query = dict(base)
            query[sec.kSecValueData] = data
            query[sec.kSecAttrAccessible] = sec.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            query[sec.kSecAttrLabel] = "PDD Operations PyQt API session"
            status, _ = sec.SecItemAdd(query, None)
            if status == sec.errSecDuplicateItem:
                status = sec.SecItemUpdate(base, {sec.kSecValueData: data})
            if status != sec.errSecSuccess:
                raise OperationsAPIError("无法把登录会话保存到 macOS Keychain")

    def _read(self) -> Optional[str]:
        if not self._available:
            return None
        sec = self._security
        query = self._base_query()
        query[sec.kSecReturnData] = True
        query[sec.kSecMatchLimit] = sec.kSecMatchLimitOne
        # Do not share the write/delete lock here. Security.framework is thread-safe,
        # and a locked login keychain may block this daemon read indefinitely. Holding
        # the shared lock would then deadlock later login/logout save/delete calls.
        status, data = sec.SecItemCopyMatching(query, None)
        if status == sec.errSecItemNotFound:
            return None
        if status != sec.errSecSuccess:
            return None
        try:
            value = bytes(data).decode("utf-8").strip()
            return value or None
        except Exception:
            return None

    def read(self, timeout: float = 1.5) -> Optional[str]:
        if not self._available:
            return None
        # Security.framework can block while the login keychain is locked.  A daemon
        # thread gives the Qt launch path a real deadline and, unlike
        # ThreadPoolExecutor, is not joined again by Python during interpreter exit.
        results: Queue[Optional[str]] = Queue(maxsize=1)

        def run() -> None:
            try:
                results.put_nowait(self._read())
            except Exception:
                try:
                    results.put_nowait(None)
                except Exception:
                    pass

        worker = threading.Thread(target=run, name="pyqt-keychain-read", daemon=True)
        worker.start()
        try:
            return results.get(timeout=max(0.05, float(timeout)))
        except Empty:
            return None

    def delete(self) -> None:
        if not self._available:
            return
        sec = self._security
        with self._lock:
            status = sec.SecItemDelete(self._base_query())
        if status not in (sec.errSecSuccess, sec.errSecItemNotFound):
            raise OperationsAPIError("无法从 macOS Keychain 删除登录会话")


@dataclass(frozen=True)
class SessionUser:
    id: int
    username: str
    display_name: str
    role: str
    active: bool
    shop_ids: tuple[str, ...]
    permissions: tuple[str, ...]

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "SessionUser":
        return cls(
            id=int(payload.get("id") or 0),
            username=str(payload.get("username") or ""),
            display_name=str(payload.get("display_name") or payload.get("username") or ""),
            role=str(payload.get("role") or "viewer"),
            active=bool(payload.get("active", True)),
            shop_ids=tuple(sorted({str(x) for x in payload.get("shop_ids") or [] if str(x)})),
            permissions=tuple(str(x) for x in payload.get("permissions") or []),
        )

    def has_permission(self, permission: str) -> bool:
        return "*" in self.permissions or permission in self.permissions

    def can_access_shop(self, shop_id: str) -> bool:
        return self.role in {"owner", "admin"} or str(shop_id) in set(self.shop_ids)


class OperationsAPIClient:
    """Synchronous local API client with one authenticated RBAC session."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        *,
        session: Optional[requests.Session] = None,
        token_store: Optional[_SessionTokenStore] = None,
    ):
        self.base_url = (base_url or os.getenv("PDD_OPERATIONS_API_BASE_URL") or DEFAULT_API_BASE_URL).rstrip("/")
        if not self.base_url.startswith(("http://", "https://")):
            raise ValueError("API 地址必须使用 http 或 https")
        self._session = session or requests.Session()
        self._token_store = token_store or _SessionTokenStore(self.base_url)
        self._state_lock = threading.RLock()
        self._token: Optional[str] = None
        self._user: Optional[SessionUser] = None

    @property
    def user(self) -> Optional[SessionUser]:
        with self._state_lock:
            return self._user

    @property
    def authenticated(self) -> bool:
        return self.user is not None

    @property
    def permissions(self) -> frozenset[str]:
        user = self.user
        return frozenset(user.permissions if user else ())

    @property
    def allowed_shop_ids(self) -> Optional[frozenset[str]]:
        user = self.user
        if user is None:
            return frozenset()
        if user.role in {"owner", "admin"}:
            return None
        return frozenset(user.shop_ids)

    def has_permission(self, permission: str) -> bool:
        user = self.user
        return bool(user and user.has_permission(permission))

    @staticmethod
    def path_segment(value: Any) -> str:
        return quote(str(value), safe="")

    def _headers(self, authenticated: bool) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if authenticated:
            with self._state_lock:
                token = self._token
            if not token:
                raise OperationsAPIError("请先登录运营后台", status_code=401)
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Optional[Mapping[str, Any]] = None,
        data: Any = None,
        files: Any = None,
        authenticated: bool = True,
        timeout: float = 60.0,
    ) -> Any:
        if not path.startswith("/"):
            path = "/" + path
        url = self.base_url + path
        headers = self._headers(authenticated)
        # requests sets multipart Content-Type when files= is provided; avoid forcing JSON.
        if files is not None:
            headers.pop("Content-Type", None)
        try:
            response = self._session.request(
                method.upper(),
                url,
                headers=headers,
                json=json,
                params=params,
                data=data,
                files=files,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise OperationsAPIError("无法连接本机运营服务，请确认服务已启动") from exc

        if not 200 <= response.status_code < 300:
            detail = None
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    detail = payload.get("detail")
            except ValueError:
                detail = None
            if response.status_code == 401 and authenticated:
                self.clear_session(delete_saved=True)
            raise OperationsAPIError(str(detail or f"请求失败（HTTP {response.status_code}）"), status_code=response.status_code)

        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise OperationsAPIError("运营服务返回了无法解析的数据") from exc

    def get(self, path: str, **kwargs) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> Any:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs) -> Any:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs) -> Any:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs) -> Any:
        return self.request("DELETE", path, **kwargs)

    def health(self) -> Dict[str, Any]:
        payload = self.get("/api/health", authenticated=False, timeout=5)
        return dict(payload or {})

    def bootstrap(self, username: str, display_name: str, password: str) -> Dict[str, Any]:
        return dict(self.post(
            "/api/bootstrap",
            json={"username": username, "display_name": display_name, "password": password},
            authenticated=False,
            timeout=20,
        ) or {})

    def login(self, username: str, password: str) -> SessionUser:
        payload = self.post(
            "/api/auth/login",
            json={"username": username, "password": password, "client_name": "pyqt"},
            authenticated=False,
            timeout=20,
        )
        token = str((payload or {}).get("token") or "")
        if not token:
            raise OperationsAPIError("登录响应缺少会话令牌")
        with self._state_lock:
            self._token = token
        try:
            user = self.refresh_me()
            # Keychain failure should not invalidate an otherwise valid in-memory login.
            try:
                self._token_store.save(token)
            except OperationsAPIError:
                pass
            return user
        except Exception:
            self.clear_session(delete_saved=False)
            raise

    def refresh_me(self) -> SessionUser:
        payload = self.get("/api/me", timeout=10)
        user = SessionUser.from_payload(payload or {})
        if not user.id or not user.username:
            raise OperationsAPIError("运营服务返回的用户信息不完整")
        with self._state_lock:
            self._user = user
        return user

    def restore_session(self) -> Optional[SessionUser]:
        token = self._token_store.read(timeout=1.5)
        if not token:
            return None
        with self._state_lock:
            self._token = token
        try:
            return self.refresh_me()
        except OperationsAPIError:
            self.clear_session(delete_saved=True)
            return None

    def logout(self) -> None:
        if self.authenticated:
            try:
                self.post("/api/auth/logout", timeout=10)
            except OperationsAPIError:
                pass
        self.clear_session(delete_saved=True)

    def clear_session(self, *, delete_saved: bool = True) -> None:
        with self._state_lock:
            self._token = None
            self._user = None
        if delete_saved:
            try:
                self._token_store.delete()
            except OperationsAPIError:
                pass

    def require_permission(self, permission: str) -> None:
        if not self.has_permission(permission):
            raise OperationsAPIError("当前账号没有执行此操作的权限", status_code=403)

    def filter_shop_ids(self, shop_ids: Iterable[str]) -> list[str]:
        allowed = self.allowed_shop_ids
        values = [str(x) for x in shop_ids]
        return values if allowed is None else [x for x in values if x in allowed]


operations_api = OperationsAPIClient()
