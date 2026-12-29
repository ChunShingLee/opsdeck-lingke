"""Prompt, skill and reviewed-learning governance for the customer agent.

The service is additive and never clears legacy data. Learning is proposal-only:
observations can create candidates, but a reviewer must approve and explicitly
publish before production prompt/skill content changes.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Iterable, Iterator, List, Optional

from sqlalchemy import select

from config import config as app_config
from database.db_manager import db_manager as default_db_manager
from database.models import (
    AgentConfigVersion,
    AgentFeedback,
    AgentSkill,
    Base,
    LearningProposal,
    PromptProfile,
)


def _loads(value: Optional[str], default: Any):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _string_list(value: Any) -> List[str]:
    """Normalize operator-entered list fields without splitting strings into chars."""
    if value is None:
        return []
    if isinstance(value, str):
        values = value.splitlines()
    elif isinstance(value, Iterable):
        values = value
    else:
        values = [value]
    return [str(item).strip() for item in values if str(item).strip()]


class AgentGovernanceService:
    def __init__(self, database_manager=None, config_obj=None):
        self.db_manager = database_manager or default_db_manager
        self.config = config_obj or app_config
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
    def _proposal_dict(row: LearningProposal) -> Dict[str, Any]:
        evidence = _loads(row.evidence, [])
        shop_id = ""
        knowledge_type = ""
        if isinstance(evidence, list):
            for item in evidence:
                if not isinstance(item, dict):
                    continue
                if not shop_id:
                    shop_id = str(item.get("shop_id") or "").strip()
                if not knowledge_type and item.get("knowledge_type"):
                    knowledge_type = str(item.get("knowledge_type") or "").strip()
        if row.proposal_type == "platform_rule":
            knowledge_type = "platform"
        elif row.proposal_type == "knowledge" and knowledge_type not in {"cs", "platform", "product"}:
            knowledge_type = knowledge_type or "cs"
        # shop_id may only live on target_resource_id for unpublished knowledge drafts
        if not shop_id and row.proposal_type in {"knowledge", "platform_rule"} and row.status != "published":
            shop_id = str(row.target_resource_id or "").strip()
        return {
            "id": row.id, "proposal_type": row.proposal_type, "title": row.title,
            "rationale": row.rationale or "", "current_content": row.current_content or "",
            "proposed_content": row.proposed_content, "evidence": evidence,
            "target_resource_id": row.target_resource_id, "status": row.status,
            "created_by": row.created_by, "reviewed_by": row.reviewed_by,
            "review_note": row.review_note or "",
            "reviewed_at": row.reviewed_at.isoformat(timespec="seconds") if row.reviewed_at else None,
            "published_at": row.published_at.isoformat(timespec="seconds") if row.published_at else None,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
            "shop_id": shop_id or None,
            "knowledge_type": knowledge_type or None,
        }

    @staticmethod
    def _prompt_dict(row: PromptProfile) -> Dict[str, Any]:
        return {
            "id": row.id, "name": row.name, "description": row.description or "",
            "role_prompt": row.role_prompt or "", "tone": row.tone or "",
            "response_style": row.response_style or "",
            "language_policy": row.language_policy or "",
            "few_shot_examples": _string_list(_loads(row.few_shot_examples, [])),
            "instructions": _string_list(_loads(row.instructions, [])),
            "forbidden_topics": _string_list(_loads(row.forbidden_topics, [])),
            "handoff_rules": _string_list(_loads(row.handoff_rules, [])),
            "active": bool(row.active), "version": row.version,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
        }

    @staticmethod
    def _skill_dict(row: AgentSkill) -> Dict[str, Any]:
        return {
            "id": row.id, "name": row.name, "description": row.description or "",
            "content": row.content, "enabled": bool(row.enabled),
            "risk_level": row.risk_level, "source": row.source, "version": row.version,
            "trigger_phrases": _string_list(_loads(row.trigger_phrases, [])),
            "required_tools": _string_list(_loads(row.required_tools, [])),
            "success_criteria": _string_list(_loads(row.success_criteria, [])),
            "priority": int(row.priority if row.priority is not None else 100),
            "scope": row.scope or "global",
            "hit_count": int(getattr(row, "hit_count", 0) or 0),
            "last_hit_at": row.last_hit_at.isoformat(timespec="seconds") if getattr(row, "last_hit_at", None) else None,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
            "updated_at": row.updated_at.isoformat(timespec="seconds") if row.updated_at else None,
        }

    @staticmethod
    def _feedback_dict(row: AgentFeedback) -> Dict[str, Any]:
        return {
            "id": row.id,
            "shop_id": row.shop_raw_id,
            "message_record_id": row.message_record_id,
            "feedback_type": row.feedback_type,
            "original_reply": row.original_reply or "",
            "corrected_reply": row.corrected_reply or "",
            "metadata": _loads(row.metadata_json, {}),
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat(timespec="seconds") if row.created_at else None,
        }

    
    def list_prompt_profiles(self) -> List[Dict[str, Any]]:
        with self.db_manager.Session() as session:
            rows = list(session.scalars(select(PromptProfile).order_by(PromptProfile.active.desc(), PromptProfile.updated_at.desc())))
            return [self._prompt_dict(row) for row in rows]

    def save_prompt_profile(self, data: Dict[str, Any], *, actor: str, profile_id: Optional[int] = None) -> Dict[str, Any]:
        with self._session() as session:
            row = session.get(PromptProfile, profile_id) if profile_id else None
            if profile_id is not None and row is None:
                raise ValueError("Prompt 不存在")

            is_new = row is None
            if "name" in data and data["name"] is not None:
                candidate_name = str(data["name"]).strip()
                if not candidate_name:
                    raise ValueError("Prompt 名称不能为空")
            elif is_new:
                candidate_name = "未命名 Prompt"
            else:
                candidate_name = row.name

            duplicate_stmt = select(PromptProfile).where(PromptProfile.name == candidate_name)
            if not is_new:
                duplicate_stmt = duplicate_stmt.where(PromptProfile.id != row.id)
            if session.scalar(duplicate_stmt) is not None:
                raise ValueError("Prompt 名称已存在")

            if is_new:
                row = PromptProfile(name=candidate_name, created_by=actor)
                session.add(row)
            else:
                session.add(AgentConfigVersion(
                    config_type="prompt", resource_id=str(row.id), version=row.version,
                    content=_dumps(self._prompt_dict(row)), created_by=actor,
                ))
                row.version += 1
            for field in (
                "name", "description", "role_prompt", "tone", "response_style",
                "language_policy",
            ):
                if field in data and data[field] is not None:
                    setattr(row, field, str(data[field]).strip())
            for field in (
                "few_shot_examples", "instructions", "forbidden_topics", "handoff_rules",
            ):
                if field in data and data[field] is not None:
                    setattr(row, field, _dumps(_string_list(data[field])))
            if data.get("active") is True:
                for other in session.scalars(select(PromptProfile).where(PromptProfile.active.is_(True))):
                    other.active = False
                row.active = True
            elif "active" in data:
                row.active = bool(data["active"])
            row.updated_at = datetime.now()
            session.flush()
            return self._prompt_dict(row)

    def list_skills(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        with self.db_manager.Session() as session:
            stmt = select(AgentSkill)
            if enabled_only:
                stmt = stmt.where(AgentSkill.enabled.is_(True))
            rows = list(session.scalars(stmt.order_by(
                AgentSkill.enabled.desc(), AgentSkill.priority.asc(), AgentSkill.updated_at.desc()
            )))
            return [self._skill_dict(row) for row in rows]

    def save_skill(self, data: Dict[str, Any], *, actor: str, skill_id: Optional[int] = None) -> Dict[str, Any]:
        with self._session() as session:
            row = session.get(AgentSkill, skill_id) if skill_id else None
            if skill_id is not None and row is None:
                raise ValueError("Skill 不存在")
            name = str(data.get("name") if "name" in data else (row.name if row else "") or "").strip()
            content = str(data.get("content") if "content" in data else (row.content if row else "") or "").strip()
            if not name or not content:
                raise ValueError("Skill 名称和内容不能为空")
            if row is None:
                if session.scalar(select(AgentSkill).where(AgentSkill.name == name)) is not None:
                    raise ValueError("Skill 名称已存在")
                row = AgentSkill(name=name, content=content, created_by=actor)
                session.add(row)
            else:
                session.add(AgentConfigVersion(
                    config_type="skill", resource_id=str(row.id), version=row.version,
                    content=_dumps(self._skill_dict(row)), created_by=actor,
                ))
                row.version += 1
                duplicate = session.scalar(
                    select(AgentSkill).where(AgentSkill.name == name, AgentSkill.id != row.id)
                )
                if duplicate is not None:
                    raise ValueError("Skill 名称已存在")
            row.name = name
            row.content = content
            row.description = str(data.get("description") or row.description or "").strip()
            if "enabled" in data:
                row.enabled = bool(data["enabled"])
            row.risk_level = str(data.get("risk_level") or row.risk_level or "low")
            row.source = str(data.get("source") or row.source or "local")
            for field in ("trigger_phrases", "required_tools", "success_criteria"):
                if field in data and data[field] is not None:
                    setattr(row, field, _dumps(_string_list(data[field])))
            if "priority" in data and data["priority"] is not None:
                try:
                    priority = int(data["priority"])
                except (TypeError, ValueError) as exc:
                    raise ValueError("Skill 优先级必须是 0 到 1000 的整数") from exc
                if not 0 <= priority <= 1000:
                    raise ValueError("Skill 优先级必须是 0 到 1000 的整数")
                row.priority = priority
            elif row.priority is None:
                row.priority = 100
            if "scope" in data and data["scope"] is not None:
                scope = str(data["scope"]).strip()
                if not scope:
                    raise ValueError("Skill 作用域不能为空")
                row.scope = scope
            elif not row.scope:
                row.scope = "global"
            row.updated_at = datetime.now()
            session.flush()
            return self._skill_dict(row)

    def set_skill_enabled(self, skill_id: int, enabled: bool, *, actor: str) -> Dict[str, Any]:
        with self._session() as session:
            row = session.get(AgentSkill, int(skill_id))
            if row is None:
                raise ValueError("Skill 不存在")
            session.add(AgentConfigVersion(
                config_type="skill", resource_id=str(row.id), version=row.version,
                content=_dumps(self._skill_dict(row)), created_by=actor,
            ))
            row.version += 1
            row.enabled = bool(enabled)
            row.updated_at = datetime.now()
            session.flush()
            return self._skill_dict(row)


    def record_skill_hits(
        self,
        skill_ids: Optional[Iterable[int]] = None,
        *,
        surface: str = "runtime",
        query: str = "",
    ) -> Dict[str, Any]:
        """Increment hit counters for skills selected into a runtime surface.

        Fail-closed: returns empty summary on storage errors. Never mutates
        skill content, enablement, or learning proposals.
        """
        ids: List[int] = []
        for raw in skill_ids or []:
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                ids.append(value)
        # de-dupe preserve order
        seen = set()
        unique_ids: List[int] = []
        for sid in ids:
            if sid in seen:
                continue
            seen.add(sid)
            unique_ids.append(sid)
        if not unique_ids:
            return {"updated": 0, "skill_ids": [], "surface": str(surface or "runtime")[:80]}
        now = datetime.now()
        updated = 0
        try:
            with self._session() as session:
                for sid in unique_ids[:50]:
                    row = session.get(AgentSkill, sid)
                    if row is None:
                        continue
                    row.hit_count = int(getattr(row, "hit_count", 0) or 0) + 1
                    row.last_hit_at = now
                    # do not bump updated_at for pure telemetry
                    updated += 1
                session.flush()
        except Exception:
            return {"updated": 0, "skill_ids": [], "surface": str(surface or "runtime")[:80], "error": "hit_record_failed"}
        return {
            "updated": updated,
            "skill_ids": unique_ids[:50],
            "surface": str(surface or "runtime")[:80],
            "query": str(query or "")[:200],
            "recorded_at": now.isoformat(timespec="seconds"),
        }

    def list_proposals(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.db_manager.Session() as session:
            stmt = select(LearningProposal)
            if status:
                stmt = stmt.where(LearningProposal.status == status)
            rows = list(session.scalars(stmt.order_by(LearningProposal.updated_at.desc())))
            return [self._proposal_dict(row) for row in rows]

    def create_proposal(self, data: Dict[str, Any], *, actor: str) -> Dict[str, Any]:
        proposal_type = str(data.get("proposal_type") or "").strip()
        if proposal_type not in {"prompt", "skill", "knowledge", "platform_rule"}:
            raise ValueError("proposal_type 必须是 prompt、skill、knowledge 或 platform_rule")
        proposed = str(data.get("proposed_content") or "").strip()
        if not proposed:
            raise ValueError("建议内容不能为空")
        with self._session() as session:
            row = LearningProposal(
                proposal_type=proposal_type,
                title=str(data.get("title") or "未命名学习建议").strip(),
                rationale=str(data.get("rationale") or "").strip() or None,
                current_content=str(data.get("current_content") or "").strip() or None,
                proposed_content=proposed,
                evidence=_dumps(data.get("evidence") or []),
                target_resource_id=str(data.get("target_resource_id")) if data.get("target_resource_id") else None,
                status="pending_review", created_by=actor,
            )
            session.add(row)
            session.flush()
            return self._proposal_dict(row)

    def review_proposal(self, proposal_id: int, *, approve: bool, actor: str, note: str = "") -> Dict[str, Any]:
        with self._session() as session:
            row = session.get(LearningProposal, int(proposal_id))
            if row is None:
                raise ValueError("学习建议不存在")
            if row.status != "pending_review":
                raise ValueError("仅待审核建议可以审核")
            row.status = "approved" if approve else "rejected"
            row.reviewed_by = actor
            row.review_note = note or None
            row.reviewed_at = datetime.now()
            row.updated_at = datetime.now()
            session.flush()
            return self._proposal_dict(row)

    @staticmethod
    def _evidence_shop_and_knowledge(snapshot: Dict[str, Any]) -> tuple[str, str, str, bool]:
        """Extract shop_id / knowledge_type / tags / enabled for knowledge publish."""
        evidence = snapshot.get("evidence") or []
        shop_id = ""
        knowledge_type = "cs"
        tags = ""
        enabled = False
        if isinstance(evidence, list):
            for item in evidence:
                if not isinstance(item, dict):
                    continue
                if not shop_id:
                    shop_id = str(item.get("shop_id") or "").strip()
                if item.get("knowledge_type"):
                    knowledge_type = str(item.get("knowledge_type")).strip() or knowledge_type
                if item.get("tags"):
                    raw_tags = item.get("tags")
                    if isinstance(raw_tags, list):
                        tags = ",".join(str(x).strip() for x in raw_tags if str(x).strip())
                    else:
                        tags = str(raw_tags).strip()
                if "enabled_on_publish" in item:
                    enabled = bool(item.get("enabled_on_publish"))
        if snapshot.get("proposal_type") == "platform_rule":
            knowledge_type = "platform"
        if not shop_id and snapshot.get("target_resource_id"):
            # Allow operators to put shop_id into target_resource_id as a fallback.
            shop_id = str(snapshot.get("target_resource_id") or "").strip()
        return shop_id, knowledge_type, tags, enabled

    def publish_proposal(self, proposal_id: int, *, actor: str) -> Dict[str, Any]:
        with self.db_manager.Session() as session:
            row = session.get(LearningProposal, int(proposal_id))
            if row is None:
                raise ValueError("学习建议不存在")
            snapshot = self._proposal_dict(row)
        if snapshot["status"] != "approved":
            raise ValueError("学习建议必须先审核通过才能发布")
        if snapshot["proposal_type"] == "skill":
            content = _loads(snapshot["proposed_content"], None)
            payload = content if isinstance(content, dict) else {
                "name": snapshot["title"], "content": snapshot["proposed_content"], "enabled": True,
            }
            if not isinstance(payload, dict):
                payload = {
                    "name": snapshot["title"],
                    "content": str(snapshot["proposed_content"] or ""),
                    "enabled": True,
                }
            # Merge ranking triggers from evidence (workbench learn) unless author already set them.
            if not payload.get("trigger_phrases"):
                evidence = snapshot.get("evidence") or []
                phrases: List[str] = []
                if isinstance(evidence, list):
                    for item in evidence:
                        if not isinstance(item, dict):
                            continue
                        raw = item.get("trigger_phrases") or item.get("triggers") or []
                        if isinstance(raw, str):
                            raw = [raw]
                        if isinstance(raw, list):
                            for phrase in raw:
                                text_phrase = str(phrase or "").strip()
                                if text_phrase and text_phrase not in phrases:
                                    phrases.append(text_phrase)
                if phrases:
                    payload["trigger_phrases"] = phrases[:20]
            # Default enabled on explicit publish of approved skill proposals.
            if "enabled" not in payload:
                payload["enabled"] = True
            target = int(snapshot["target_resource_id"]) if snapshot["target_resource_id"] else None
            published = self.save_skill(payload, actor=actor, skill_id=target)
        elif snapshot["proposal_type"] == "prompt":
            content = _loads(snapshot["proposed_content"], None)
            payload = content if isinstance(content, dict) else {
                "name": snapshot["title"], "role_prompt": snapshot["proposed_content"], "active": False,
            }
            target = int(snapshot["target_resource_id"]) if snapshot["target_resource_id"] else None
            published = self.save_prompt_profile(payload, actor=actor, profile_id=target)
        elif snapshot["proposal_type"] in {"knowledge", "platform_rule"}:
            from database.knowledge_service import KnowledgeService

            shop_id, knowledge_type, tags, enabled = self._evidence_shop_and_knowledge(snapshot)
            if not shop_id:
                raise ValueError(
                    "知识类提案缺少 shop_id（evidence.shop_id）。"
                    "语料导入生成的提案会自动带上；手工提案请在 evidence 中提供 shop_id，"
                    "或把店铺 ID 填到 target_resource_id。"
                )
            if knowledge_type not in {"cs", "platform", "product"}:
                knowledge_type = "cs" if snapshot["proposal_type"] == "knowledge" else "platform"
            if knowledge_type == "product":
                raise ValueError("产品知识请走拼多多产品同步或知识库手工录入，学习提案不支持自动发布产品知识")
            # Safety: published knowledge from learning always starts disabled unless
            # evidence explicitly opts in (corpus ingest always sets false).
            service = KnowledgeService(config_obj=self.config, database_manager=self.db_manager)
            tag_value = tags or "语料导入,待启用"
            published = service.create_knowledge_item(
                knowledge_type=knowledge_type,
                shop_id=shop_id,
                title=snapshot["title"],
                content=snapshot["proposed_content"],
                tags=tag_value,
                enabled=bool(enabled),
                scope="shop",
            )
            # Persist shop/knowledge_type on evidence so Learning list can deep-link
            # even when operators only put shop_id into target_resource_id as a fallback.
            evidence = snapshot.get("evidence") if isinstance(snapshot.get("evidence"), list) else []
            has_shop = any(isinstance(item, dict) and str(item.get("shop_id") or "").strip() for item in evidence)
            if not has_shop:
                evidence = list(evidence)
                evidence.append({
                    "shop_id": shop_id,
                    "knowledge_type": knowledge_type,
                    "enabled_on_publish": bool(enabled),
                    "source": "publish_shop_fallback",
                })
                snapshot["evidence"] = evidence
        else:
            raise ValueError(f"不支持发布的提案类型: {snapshot['proposal_type']}")
        published_id = None
        if isinstance(published, dict):
            raw_id = published.get("id")
            if raw_id is not None and str(raw_id).strip() != "":
                published_id = str(raw_id).strip()
        with self._session() as session:
            row = session.get(LearningProposal, int(proposal_id))
            row.status = "published"
            row.published_at = datetime.now()
            row.updated_at = datetime.now()
            if snapshot.get("proposal_type") in {"knowledge", "platform_rule"} and snapshot.get("evidence") is not None:
                # Keep enriched shop/knowledge_type evidence durable for deep-links.
                row.evidence = _dumps(snapshot.get("evidence") or [])
            # Always persist the real production resource id.
            # Knowledge proposals may temporarily put shop_id into target_resource_id as a
            # publish fallback; after create, overwrite with the knowledge item id so the
            # Learning list can deep-link to the draft that still needs manual enable.
            if published_id:
                row.target_resource_id = published_id
            session.flush()
            result = self._proposal_dict(row)
        result["published_resource"] = published
        if isinstance(published, dict):
            summary_type = snapshot.get("proposal_type")
            knowledge_type = None
            shop_id = None
            if summary_type in {"knowledge", "platform_rule"}:
                shop_id, knowledge_type, _tags, _enabled = self._evidence_shop_and_knowledge(snapshot)
                if knowledge_type not in {"cs", "platform", "product"}:
                    knowledge_type = "cs" if summary_type == "knowledge" else "platform"
                if not shop_id and isinstance(published, dict):
                    shop_id = str(published.get("shop_id") or "").strip() or None
            result["published_resource_summary"] = {
                "id": published.get("id"),
                "name": published.get("name") or published.get("title") or snapshot.get("title"),
                "type": summary_type,
                "enabled": published.get("enabled"),
                "active": published.get("active"),
                "hit_count": published.get("hit_count"),
                "shop_id": shop_id or published.get("shop_id"),
                "knowledge_type": knowledge_type or published.get("type") or published.get("knowledge_type"),
            }
        return result

    def list_feedback(
        self, *, limit: int = 100, shop_id: Optional[str] = None, feedback_ids: Optional[Iterable[int]] = None
    ) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 100), 500))
        with self.db_manager.Session() as session:
            stmt = select(AgentFeedback)
            ids = [int(value) for value in (feedback_ids or [])]
            if ids:
                stmt = stmt.where(AgentFeedback.id.in_(ids))
            if shop_id:
                stmt = stmt.where(AgentFeedback.shop_raw_id == str(shop_id))
            rows = list(session.scalars(stmt.order_by(AgentFeedback.created_at.desc()).limit(safe_limit)))
            result = [self._feedback_dict(row) for row in rows]
        if ids:
            order = {value: index for index, value in enumerate(ids)}
            result.sort(key=lambda item: order.get(int(item["id"]), len(order)))
        return result

    def add_feedback(self, data: Dict[str, Any], *, actor: str) -> Dict[str, Any]:
        if not bool(self.config.get("learning.enabled", True)):
            raise ValueError("安全学习已停用，不能记录新的学习反馈")
        original = str(data.get("original_reply") or "").strip()
        corrected = str(data.get("corrected_reply") or "").strip()
        metadata = data.get("metadata") or {}
        if not original and not corrected and not metadata:
            raise ValueError("反馈至少需要原回复、纠正回复或说明")
        with self._session() as session:
            row = AgentFeedback(
                shop_raw_id=str(data.get("shop_id")) if data.get("shop_id") else None,
                message_record_id=data.get("message_record_id"),
                feedback_type=str(data.get("feedback_type") or "manual_correction"),
                original_reply=original or None, corrected_reply=corrected or None,
                metadata_json=_dumps(metadata), created_by=actor,
            )
            session.add(row)
            session.flush()
            return self._feedback_dict(row)

    def generate_proposal_from_feedback(
        self, data: Dict[str, Any], *, actor: str, generator: Any
    ) -> Dict[str, Any]:
        """Ask Hermes to turn feedback into one pending-review proposal.

        The generator only supplies candidate text. This method always persists the
        result through ``create_proposal`` so the status is locked to
        ``pending_review`` and no production resource is mutated.
        """
        if not bool(self.config.get("learning.enabled", True)):
            raise ValueError("安全学习已停用，不能生成学习提案")
        proposal_type = str(data.get("proposal_type") or "").strip()
        if proposal_type not in {"prompt", "skill", "knowledge", "platform_rule"}:
            raise ValueError("不支持的学习建议类型")
        feedback_ids = [int(value) for value in (data.get("feedback_ids") or [])]
        feedback = self.list_feedback(
            limit=int(data.get("limit") or 20),
            shop_id=str(data.get("shop_id")) if data.get("shop_id") else None,
            feedback_ids=feedback_ids or None,
        )
        if feedback_ids and len(feedback) != len(set(feedback_ids)):
            raise ValueError("部分反馈不存在，无法生成可审计提案")
        if not feedback:
            raise ValueError("没有可供 Hermes 分析的反馈")
        candidate = generator.generate_proposal(
            proposal_type=proposal_type,
            feedback=feedback,
            runtime_context=self.runtime_context(),
            instructions=str(data.get("instructions") or ""),
            target_resource_id=(str(data.get("target_resource_id")) if data.get("target_resource_id") else None),
        )
        evidence = [
            {
                "kind": "agent_feedback",
                "feedback_id": item["id"],
                "shop_id": item.get("shop_id"),
                "feedback_type": item.get("feedback_type"),
                "created_at": item.get("created_at"),
            }
            for item in feedback
        ]
        return self.create_proposal(
            {
                "proposal_type": proposal_type,
                "title": candidate.get("title"),
                "rationale": candidate.get("rationale"),
                "current_content": candidate.get("current_content"),
                "proposed_content": candidate.get("proposed_content"),
                "target_resource_id": candidate.get("target_resource_id") or data.get("target_resource_id"),
                "evidence": evidence,
            },
            actor=f"hermes:{actor}",
        )

    def runtime_context(self) -> Dict[str, Any]:
        profiles = self.list_prompt_profiles()
        active = next((row for row in profiles if row["active"]), None)
        if active is None:
            active = {
                "id": None,
                "name": "config-default",
                "description": "来自 config.json 的兼容 Prompt",
                "role_prompt": self.config.get("prompt.role_prompt", ""),
                "tone": self.config.get("prompt.tone", ""),
                "response_style": self.config.get("prompt.response_style", ""),
                "language_policy": self.config.get("prompt.language_policy", ""),
                "few_shot_examples": self.config.get("prompt.few_shot_examples", []) or [],
                "instructions": self.config.get("prompt.instructions", []) or [],
                "forbidden_topics": self.config.get("prompt.forbidden_topics", []) or [],
                "handoff_rules": self.config.get("prompt.handoff_rules", []) or [],
                "active": True,
                "version": 1,
                "source": "config",
            }
        return {
            "prompt": active,
            "skills": self.list_skills(enabled_only=True),
            "learning": {
                "enabled": bool(self.config.get("learning.enabled", True)),
                "proposal_only": True,
                "auto_publish": False,
            },
        }
