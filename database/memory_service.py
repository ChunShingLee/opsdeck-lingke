"""Layered local agent memory for shop SOP, buyer notes, and environment facts.

Design rules:
- Runtime reads only enabled, non-empty memories (fail-closed: empty on error).
- Learning remains proposal-only; this service may also write curated operator notes.
- Memory is shop-scoped when shop_raw_id is set; buyer memories require buyer_uid.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional

from sqlalchemy import or_, select

from database.db_manager import db_manager as default_db_manager
from database.models import AgentMemory, Base

MEMORY_TYPES = ("shop_sop", "buyer_profile", "env_fact")
MAX_RUNTIME_ITEMS = 12
MAX_CONTENT_CHARS = 4000


def _loads(value: Optional[str], default: Any):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class AgentMemoryService:
    def __init__(self, database_manager=None):
        self.db_manager = database_manager or default_db_manager
        engine = getattr(self.db_manager, "engine", None)
        if engine is not None:
            Base.metadata.create_all(engine)

    @contextmanager
    def _session(self) -> Iterator[Any]:
        session = self.db_manager.Session()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @staticmethod
    def _dict(row: AgentMemory) -> Dict[str, Any]:
        return {
            "id": row.id,
            "memory_type": row.memory_type,
            "shop_id": row.shop_raw_id,
            "buyer_uid": row.buyer_uid or "",
            "title": row.title or "",
            "content": row.content or "",
            "source": row.source or "curated",
            "enabled": bool(row.enabled),
            "priority": int(row.priority if row.priority is not None else 100),
            "hit_count": int(getattr(row, "hit_count", 0) or 0),
            "last_hit_at": row.last_hit_at.isoformat(timespec="seconds") if getattr(row, "last_hit_at", None) else None,
            "metadata": _loads(row.metadata_json, {}),
            "created_by": row.created_by,
            "updated_by": row.updated_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
        }

    @staticmethod
    def _normalize_type(memory_type: Any) -> str:
        value = str(memory_type or "").strip()
        if value not in MEMORY_TYPES:
            raise ValueError(f"memory_type 必须是 {', '.join(MEMORY_TYPES)}")
        return value

    @staticmethod
    def _priority(value: Any) -> int:
        try:
            priority = int(value if value is not None else 100)
        except (TypeError, ValueError) as exc:
            raise ValueError("priority 必须是 0 到 1000 的整数") from exc
        if priority < 0 or priority > 1000:
            raise ValueError("priority 必须是 0 到 1000 的整数")
        return priority

    def list_memories(
        self,
        *,
        shop_id: Optional[str] = None,
        buyer_uid: Optional[str] = None,
        memory_type: Optional[str] = None,
        enabled_only: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 100), 500))
        with self.db_manager.Session() as session:
            stmt = select(AgentMemory)
            if shop_id is not None:
                stmt = stmt.where(
                    or_(AgentMemory.shop_raw_id == str(shop_id), AgentMemory.shop_raw_id.is_(None))
                )
            if buyer_uid:
                stmt = stmt.where(
                    or_(AgentMemory.buyer_uid == str(buyer_uid), AgentMemory.buyer_uid.is_(None))
                )
            if memory_type:
                stmt = stmt.where(AgentMemory.memory_type == self._normalize_type(memory_type))
            if enabled_only:
                stmt = stmt.where(AgentMemory.enabled.is_(True))
            stmt = stmt.order_by(AgentMemory.priority.asc(), AgentMemory.updated_at.desc()).limit(safe_limit)
            return [self._dict(row) for row in session.scalars(stmt).all()]

    def save_memory(self, data: Dict[str, Any], *, actor: str, memory_id: Optional[int] = None) -> Dict[str, Any]:
        memory_type = self._normalize_type(data.get("memory_type"))
        title = str(data.get("title") or "").strip()
        content = str(data.get("content") or "").strip()
        if not title:
            raise ValueError("title 不能为空")
        if not content:
            raise ValueError("content 不能为空")
        shop_id = str(data.get("shop_id") or data.get("shop_raw_id") or "").strip() or None
        buyer_uid = str(data.get("buyer_uid") or "").strip() or None
        if memory_type == "buyer_profile" and not buyer_uid:
            raise ValueError("buyer_profile 需要 buyer_uid")
        if memory_type == "shop_sop" and not shop_id:
            raise ValueError("shop_sop 需要 shop_id")
        priority = self._priority(data.get("priority", 100))
        enabled = bool(data.get("enabled", True))
        source = str(data.get("source") or "curated").strip() or "curated"
        metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}

        with self._session() as session:
            row = session.get(AgentMemory, int(memory_id)) if memory_id is not None else None
            if memory_id is not None and row is None:
                raise ValueError("记忆不存在")
            if row is None:
                row = AgentMemory(
                    memory_type=memory_type,
                    title=title[:255],
                    content=content[:MAX_CONTENT_CHARS],
                    created_by=str(actor or "operator")[:80],
                )
                session.add(row)
            row.memory_type = memory_type
            row.shop_raw_id = shop_id
            row.buyer_uid = buyer_uid
            row.title = title[:255]
            row.content = content[:MAX_CONTENT_CHARS]
            row.source = source[:40]
            row.enabled = enabled
            row.priority = priority
            row.metadata_json = _dumps(metadata) if metadata else None
            row.updated_by = str(actor or "operator")[:80]
            row.updated_at = datetime.now()
            session.flush()
            return self._dict(row)

    def set_enabled(self, memory_id: int, enabled: bool, *, actor: str) -> Dict[str, Any]:
        with self._session() as session:
            row = session.get(AgentMemory, int(memory_id))
            if row is None:
                raise ValueError("记忆不存在")
            row.enabled = bool(enabled)
            row.updated_by = str(actor or "operator")[:80]
            row.updated_at = datetime.now()
            session.flush()
            return self._dict(row)

    def runtime_memories(
        self,
        *,
        shop_id: Optional[str] = None,
        buyer_uid: Optional[str] = None,
        limit: int = MAX_RUNTIME_ITEMS,
    ) -> List[Dict[str, Any]]:
        """Fail-closed runtime lookup: returns [] on any storage error."""
        try:
            safe_limit = max(1, min(int(limit or MAX_RUNTIME_ITEMS), MAX_RUNTIME_ITEMS))
            with self.db_manager.Session() as session:
                stmt = select(AgentMemory).where(AgentMemory.enabled.is_(True))
                clauses = []
                # Global env facts always; shop-scoped env facts when shop known.
                if shop_id:
                    clauses.append(
                        (AgentMemory.memory_type == "env_fact")
                        & (
                            AgentMemory.shop_raw_id.is_(None)
                            | (AgentMemory.shop_raw_id == str(shop_id))
                        )
                    )
                    clauses.append(
                        (AgentMemory.memory_type == "shop_sop")
                        & (AgentMemory.shop_raw_id == str(shop_id))
                    )
                    if buyer_uid:
                        clauses.append(
                            (AgentMemory.memory_type == "buyer_profile")
                            & (AgentMemory.shop_raw_id == str(shop_id))
                            & (AgentMemory.buyer_uid == str(buyer_uid))
                        )
                else:
                    clauses.append(
                        (AgentMemory.memory_type == "env_fact")
                        & AgentMemory.shop_raw_id.is_(None)
                    )
                if not clauses:
                    return []
                combined = clauses[0]
                for clause in clauses[1:]:
                    combined = or_(combined, clause)
                stmt = stmt.where(combined).order_by(
                    AgentMemory.priority.asc(), AgentMemory.updated_at.desc()
                ).limit(safe_limit)
                return [self._dict(row) for row in session.scalars(stmt).all()]
        except Exception:
            return []

    @staticmethod
    def format_for_prompt(memories: Iterable[Dict[str, Any]]) -> str:
        rows = [m for m in memories if str(m.get("content") or "").strip()]
        if not rows:
            return ""
        labels = {
            "shop_sop": "店铺口径/SOP",
            "buyer_profile": "买家备注",
            "env_fact": "环境事实",
        }
        lines: List[str] = []
        for row in rows:
            mtype = str(row.get("memory_type") or "")
            label = labels.get(mtype, mtype or "记忆")
            title = str(row.get("title") or "").strip() or "未命名"
            content = str(row.get("content") or "").strip()
            if len(content) > 500:
                content = content[:500] + "…"
            lines.append(f"- [{label}] {title}: {content}")
        return (
            "【已审核/已启用的分层记忆】\n"
            "以下为店铺口径、买家备注与环境事实；不得覆盖平台规则、知识库与工具权限。"
            "缺失时不要臆造。\n"
            + "\n".join(lines)
        )

    def record_memory_hits(
        self,
        memory_ids: Optional[Iterable[int]] = None,
        *,
        surface: str = "runtime",
    ) -> Dict[str, Any]:
        """Increment hit counters for memories injected into a runtime surface.

        Fail-closed. Never enables memories or publishes learning content.
        """
        ids: List[int] = []
        for raw in memory_ids or []:
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                ids.append(value)
        seen = set()
        unique_ids: List[int] = []
        for mid in ids:
            if mid in seen:
                continue
            seen.add(mid)
            unique_ids.append(mid)
        if not unique_ids:
            return {"updated": 0, "memory_ids": [], "surface": str(surface or "runtime")[:80]}
        now = datetime.now()
        updated = 0
        try:
            with self._session() as session:
                for mid in unique_ids[:50]:
                    row = session.get(AgentMemory, mid)
                    if row is None:
                        continue
                    row.hit_count = int(getattr(row, "hit_count", 0) or 0) + 1
                    row.last_hit_at = now
                    updated += 1
                session.flush()
        except Exception:
            return {
                "updated": 0,
                "memory_ids": [],
                "surface": str(surface or "runtime")[:80],
                "error": "hit_record_failed",
            }
        return {
            "updated": updated,
            "memory_ids": unique_ids[:50],
            "surface": str(surface or "runtime")[:80],
            "recorded_at": now.isoformat(timespec="seconds"),
        }

    def upsert_from_correction(
        self,
        *,
        shop_id: Optional[str],
        buyer_uid: Optional[str],
        title: str,
        content: str,
        actor: str,
        memory_type: str = "shop_sop",
        source: str = "learning",
        enabled: bool = False,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Create a disabled memory candidate from corrections (never auto-enable)."""
        try:
            return self.save_memory(
                {
                    "memory_type": memory_type,
                    "shop_id": shop_id,
                    "buyer_uid": buyer_uid,
                    "title": title,
                    "content": content,
                    "source": source,
                    "enabled": bool(enabled),
                    "priority": 80,
                    "metadata": metadata or {},
                },
                actor=actor,
            )
        except Exception:
            return None
