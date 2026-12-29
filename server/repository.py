"""后台身份、授权、审计的数据仓库。"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from database import db_manager
from database.models import AdminUser, AuditLog, AuthSession, UserShopAccess
from server.rbac import normalize_role
from server.security import hash_password, issue_token, token_digest, verify_password


class AdminRepository:
    def has_users(self) -> bool:
        with db_manager.session_scope() as session:
            return session.query(AdminUser).count() > 0

    def bootstrap_owner(self, username: str, password: str, display_name: str = "系统所有者") -> Dict[str, Any]:
        with db_manager.session_scope() as session:
            if session.query(AdminUser).count() > 0:
                raise ValueError("后台用户已初始化")
            row = AdminUser(username=username.strip(), display_name=display_name.strip() or username, password_hash=hash_password(password), role="owner", active=True)
            session.add(row)
            session.flush()
            return self.public_user(row, [])

    def authenticate(self, username: str, password: str, client_name: str = "web") -> Optional[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            user = session.query(AdminUser).filter(AdminUser.username == username.strip()).first()
            if not user or not user.active or not verify_password(password, user.password_hash):
                return None
            raw, digest, expires = issue_token()
            session.add(AuthSession(user_id=user.id, token_hash=digest, expires_at=expires, client_name=client_name))
            shops = [x.shop_raw_id for x in session.query(UserShopAccess).filter(UserShopAccess.user_id == user.id).all()]
            return {"token": raw, "expires_at": expires.isoformat(), "user": self.public_user(user, shops)}

    def user_by_token(self, raw_token: str) -> Optional[Dict[str, Any]]:
        digest = token_digest(raw_token)
        now = datetime.now()
        with db_manager.session_scope() as session:
            auth = session.query(AuthSession).filter(
                AuthSession.token_hash == digest,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            ).first()
            if not auth:
                return None
            user = session.query(AdminUser).filter(AdminUser.id == auth.user_id, AdminUser.active == True).first()
            if not user:
                return None
            shops = [x.shop_raw_id for x in session.query(UserShopAccess).filter(UserShopAccess.user_id == user.id).all()]
            result = self.public_user(user, shops)
            result["session_id"] = auth.id
            return result

    def revoke_token(self, raw_token: str) -> bool:
        with db_manager.session_scope() as session:
            auth = session.query(AuthSession).filter(AuthSession.token_hash == token_digest(raw_token)).first()
            if not auth:
                return False
            auth.revoked_at = datetime.now()
            return True

    def create_user(self, username: str, display_name: str, password: str, role: str, shop_ids: Iterable[str]) -> Dict[str, Any]:
        role = normalize_role(role).value
        with db_manager.session_scope() as session:
            if session.query(AdminUser).filter(AdminUser.username == username.strip()).first():
                raise ValueError("用户名已存在")
            row = AdminUser(username=username.strip(), display_name=display_name.strip() or username, password_hash=hash_password(password), role=role, active=True)
            session.add(row)
            session.flush()
            if role not in {"owner", "admin"}:
                for sid in sorted({str(x) for x in shop_ids if str(x)}):
                    session.add(UserShopAccess(user_id=row.id, shop_raw_id=sid))
            return self.public_user(row, [] if role in {"owner", "admin"} else list(shop_ids))

    def update_user(self, user_id: int, *, display_name=None, role=None, active=None, password=None, shop_ids=None) -> Dict[str, Any]:
        with db_manager.session_scope() as session:
            row = session.get(AdminUser, user_id)
            if not row:
                raise ValueError("用户不存在")
            if display_name is not None:
                row.display_name = display_name.strip() or row.display_name
            if role is not None:
                row.role = normalize_role(role).value
            if active is not None:
                row.active = bool(active)
            if password:
                row.password_hash = hash_password(password)
            security_changed = password is not None or role is not None or active is False or shop_ids is not None
            if shop_ids is not None:
                session.query(UserShopAccess).filter(UserShopAccess.user_id == row.id).delete()
                if row.role not in {"owner", "admin"}:
                    for sid in sorted({str(x) for x in shop_ids if str(x)}):
                        session.add(UserShopAccess(user_id=row.id, shop_raw_id=sid))
            if security_changed:
                session.query(AuthSession).filter(
                    AuthSession.user_id == row.id,
                    AuthSession.revoked_at.is_(None),
                ).update({AuthSession.revoked_at: datetime.now()}, synchronize_session=False)
            shops = [x.shop_raw_id for x in session.query(UserShopAccess).filter(UserShopAccess.user_id == row.id).all()]
            return self.public_user(row, shops)

    def list_users(self) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            result = []
            for row in session.query(AdminUser).order_by(AdminUser.created_at.asc()).all():
                shops = [x.shop_raw_id for x in session.query(UserShopAccess).filter(UserShopAccess.user_id == row.id).all()]
                result.append(self.public_user(row, shops))
            return result

    def add_audit(self, user: Dict[str, Any], action: str, resource_type: str, resource_id: str = None, shop_id: str = None, detail: Any = None, ip_address: str = None):
        with db_manager.session_scope() as session:
            session.add(AuditLog(
                user_id=user.get("id"), username=user.get("username"), action=action,
                resource_type=resource_type, resource_id=str(resource_id) if resource_id is not None else None,
                shop_raw_id=str(shop_id) if shop_id is not None else None,
                detail=json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None,
                ip_address=ip_address,
            ))

    def list_audit(self, limit: int = 200) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            rows = session.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit).all()
            return [{"id": r.id, "username": r.username, "action": r.action, "resource_type": r.resource_type, "resource_id": r.resource_id, "shop_id": r.shop_raw_id, "detail": r.detail, "ip_address": r.ip_address, "created_at": r.created_at.isoformat()} for r in rows]

    @staticmethod
    def public_user(row: AdminUser, shops: Iterable[str]) -> Dict[str, Any]:
        return {"id": row.id, "username": row.username, "display_name": row.display_name, "role": row.role, "active": row.active, "shop_ids": sorted({str(x) for x in shops}), "created_at": row.created_at.isoformat() if row.created_at else None}


admin_repository = AdminRepository()
