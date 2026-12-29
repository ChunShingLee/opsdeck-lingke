"""RBAC 规则和店铺授权判断。"""

from __future__ import annotations

from enum import Enum
from typing import Iterable, Set


class Role(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MANAGER = "manager"
    AGENT = "agent"
    VIEWER = "viewer"


PERMISSIONS = {
    Role.OWNER: {"*"},
    Role.ADMIN: {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "account.manage", "runtime.control",
        "alert.read", "alert.resolve", "knowledge.read", "knowledge.write",
        "report.read", "report.generate", "user.manage", "audit.read", "settings.manage",
        "order.read", "order.sync", "aftersales.read", "aftersales.manage",
        "ticket.read", "ticket.manage", "appeal.read", "appeal.manage",
    },
    Role.MANAGER: {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "runtime.control",
        "alert.read", "alert.resolve", "knowledge.read", "knowledge.write",
        "report.read", "report.generate",
        "order.read", "order.sync", "aftersales.read", "aftersales.manage",
        "ticket.read", "ticket.manage", "appeal.read", "appeal.manage",
    },
    Role.AGENT: {
        "dashboard.read", "conversation.read", "conversation.reply", "shop.read", "alert.read", "alert.resolve",
        "knowledge.read", "report.read", "order.read", "aftersales.read", "ticket.read", "appeal.read",
    },
    Role.VIEWER: {"dashboard.read", "conversation.read", "shop.read", "alert.read", "report.read", "order.read", "aftersales.read", "ticket.read", "appeal.read"},
}


def normalize_role(value: str) -> Role:
    try:
        return Role(value)
    except ValueError as exc:
        raise ValueError(f"无效角色: {value}") from exc


def has_permission(role: str, permission: str) -> bool:
    perms = PERMISSIONS.get(normalize_role(role), set())
    return "*" in perms or permission in perms


def permissions_for(role: str) -> list[str]:
    perms = PERMISSIONS.get(normalize_role(role), set())
    return ["*"] if "*" in perms else sorted(perms)


def filter_shop_ids(role: str, assigned: Iterable[str], requested: str | None = None) -> Set[str] | None:
    """owner/admin 返回 None 代表全部；其他角色仅返回授权交集。"""
    normalized = normalize_role(role)
    if normalized in {Role.OWNER, Role.ADMIN}:
        return None if not requested or requested == "all" else {str(requested)}
    allowed = {str(x) for x in assigned}
    if requested and requested != "all":
        return {str(requested)} if str(requested) in allowed else set()
    return allowed
