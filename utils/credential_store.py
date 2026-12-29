"""Secure storage for Pinduoduo account credentials.

Only opaque references are persisted in SQLite.  The password/cookie payload lives in
the current macOS user's login Keychain and is never passed to the ``security`` CLI,
which would expose secrets through process arguments.
"""

from __future__ import annotations

import json
import platform
import threading
import uuid
from dataclasses import dataclass
from typing import Any, Dict, Optional, Protocol


KEYCHAIN_SERVICE = "com.pdd.operations.pinduoduo.credentials.v1"
CREDENTIAL_VERSION = 1


class CredentialStoreError(RuntimeError):
    """Base error for credential storage failures."""


class CredentialStoreUnavailableError(CredentialStoreError):
    """Raised when the platform secure store cannot be used."""


class CredentialNotFoundError(CredentialStoreError):
    """Raised when an opaque reference has no matching secure-store item."""


@dataclass(frozen=True)
class AccountCredentials:
    password: Optional[str] = None
    cookies: Any = None

    def as_payload(self) -> Dict[str, Any]:
        return {
            "version": CREDENTIAL_VERSION,
            "password": self.password,
            "cookies": self.cookies,
        }

    @classmethod
    def from_payload(cls, payload: Dict[str, Any]) -> "AccountCredentials":
        if int(payload.get("version", 0)) != CREDENTIAL_VERSION:
            raise CredentialStoreError("不支持的凭据版本")
        password = payload.get("password")
        if password is not None and not isinstance(password, str):
            raise CredentialStoreError("凭据密码字段格式无效")
        return cls(password=password, cookies=payload.get("cookies"))


class CredentialStore(Protocol):
    def new_reference(self) -> str: ...

    def put(self, reference: str, credentials: AccountCredentials) -> None: ...

    def get(self, reference: str) -> AccountCredentials: ...

    def delete(self, reference: str) -> None: ...

    def exists(self, reference: str) -> bool: ...


class MacOSKeychainCredentialStore:
    """Store encrypted account data as a generic-password Keychain item."""

    def __init__(self, service: str = KEYCHAIN_SERVICE):
        if platform.system() != "Darwin":
            raise CredentialStoreUnavailableError("拼多多凭据安全存储仅支持 macOS Keychain")
        try:
            import Security  # type: ignore
            from Foundation import NSData  # type: ignore
        except Exception as exc:  # pragma: no cover - depends on local macOS runtime
            raise CredentialStoreUnavailableError("macOS Keychain Python 桥接不可用") from exc
        self._security = Security
        self._nsdata = NSData
        self.service = service
        self._lock = threading.RLock()

    @staticmethod
    def new_reference() -> str:
        return f"pdd-account:{uuid.uuid4().hex}"

    def _base_query(self, reference: str) -> Dict[Any, Any]:
        if not isinstance(reference, str) or not reference.strip():
            raise CredentialStoreError("凭据引用不能为空")
        sec = self._security
        return {
            sec.kSecClass: sec.kSecClassGenericPassword,
            sec.kSecAttrService: self.service,
            sec.kSecAttrAccount: reference,
        }

    def _data(self, raw: bytes):
        return self._nsdata.dataWithBytes_length_(raw, len(raw))

    def _error(self, action: str, status: int) -> CredentialStoreError:
        # Never include the reference or payload in errors/logs.
        message = None
        try:
            message = self._security.SecCopyErrorMessageString(status, None)
        except Exception:
            message = None
        suffix = f"：{message}" if message else f"（状态码 {status}）"
        return CredentialStoreError(f"macOS Keychain {action}失败{suffix}")

    def put(self, reference: str, credentials: AccountCredentials) -> None:
        sec = self._security
        try:
            raw = json.dumps(
                credentials.as_payload(), ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise CredentialStoreError("凭据数据无法安全序列化") from exc

        base = self._base_query(reference)
        with self._lock:
            add_query = dict(base)
            add_query[sec.kSecValueData] = self._data(raw)
            add_query[sec.kSecAttrAccessible] = sec.kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            add_query[sec.kSecAttrLabel] = "PDD Operations account credential"
            status, _ = sec.SecItemAdd(add_query, None)
            if status == sec.errSecDuplicateItem:
                status = sec.SecItemUpdate(base, {sec.kSecValueData: self._data(raw)})
            if status != sec.errSecSuccess:
                raise self._error("写入", status)

    def get(self, reference: str) -> AccountCredentials:
        sec = self._security
        query = self._base_query(reference)
        query[sec.kSecReturnData] = True
        query[sec.kSecMatchLimit] = sec.kSecMatchLimitOne
        with self._lock:
            status, data = sec.SecItemCopyMatching(query, None)
        if status == sec.errSecItemNotFound:
            raise CredentialNotFoundError("Keychain 中不存在该凭据引用")
        if status != sec.errSecSuccess:
            raise self._error("读取", status)
        try:
            payload = json.loads(bytes(data).decode("utf-8"))
        except Exception as exc:
            raise CredentialStoreError("Keychain 凭据数据损坏") from exc
        if not isinstance(payload, dict):
            raise CredentialStoreError("Keychain 凭据格式无效")
        return AccountCredentials.from_payload(payload)

    def delete(self, reference: str) -> None:
        sec = self._security
        with self._lock:
            status = sec.SecItemDelete(self._base_query(reference))
        if status not in (sec.errSecSuccess, sec.errSecItemNotFound):
            raise self._error("删除", status)

    def exists(self, reference: str) -> bool:
        try:
            self.get(reference)
            return True
        except CredentialNotFoundError:
            return False


_default_store: Optional[CredentialStore] = None
_default_store_lock = threading.Lock()


def get_default_credential_store() -> CredentialStore:
    global _default_store
    if _default_store is None:
        with _default_store_lock:
            if _default_store is None:
                _default_store = MacOSKeychainCredentialStore()
    return _default_store
