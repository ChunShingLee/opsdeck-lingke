"""店铺诊断、待办与三层协作建议服务。

规则优先、Hermes 可选增强。所有建议默认不自动执行关键平台写操作；
生产策略/知识变更仍走学习提案审核发布链路。
诊断 findings 可沉淀为 pending_review 学习提案（proposal_only，永不自动发布）。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from database import db_manager
from database.commerce_service import commerce_service
from database.models import ActionItem, AfterSalesCase, AppealCase, MessageRecord, OperationalAlert, ServiceTicket, ShopDiagnosisRun
from database.operations_service import operations_service

logger = logging.getLogger(__name__)


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


def _loads(raw: Any, default: Any):
    if raw in (None, ""):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class DiagnosisService:
    """Deterministic diagnosis + action system used by dashboard, reports, and agents."""

    TIERS = {"auto", "semi_auto", "human_ai"}
    STATUSES = {"open", "in_progress", "done", "dismissed"}
    PRIORITIES = {"urgent", "high", "medium", "normal", "low"}
    # Findings that should seed local SOP/skill proposals (never auto-published).
    LEARNING_PROPOSAL_CODES = {
        "reply_failures",
        "high_transfer",
        "slow_reply",
        "service_score_low",
        "logistics_score_low",
    }

    def __init__(self, governance_service: Any = None):
        # Optional injection for tests; production uses AgentGovernanceService lazily.
        self._governance_service = governance_service

    def diagnose_shop(
        self,
        *,
        shop_id: str = "all",
        days: int = 7,
        actor: str = "system",
        source: str = "rules",
        create_actions: bool = True,
        create_learning_proposals: Optional[bool] = None,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        shop_key = str(shop_id or "all")
        summary = operations_service.summary(
            days,
            None if shop_key == "all" else shop_key,
        )
        dsr_rows = operations_service.latest_dsr(None if shop_key == "all" else shop_key)
        commerce = commerce_service.summary(
            shop_id=None if shop_key == "all" else shop_key,
        )
        workbench = commerce_service.list_workbench(
            shop_id=None if shop_key == "all" else shop_key,
            limit=200,
        )
        alerts = operations_service.unresolved_alerts(50)
        if shop_key != "all":
            alerts = [a for a in alerts if not a.get("shop_id") or a.get("shop_id") == shop_key]

        # 官方「服务数据」快照（拼多多商家后台官方口径）
        from database.service_data_service import service_data_service

        service_rows: List[Dict[str, Any]] = []
        if shop_key != "all":
            snap = service_data_service.latest(shop_key)
            if snap:
                service_rows.append(snap)
        else:
            seen_sid = set()
            for row in db_manager.get_all_accounts_with_details() or []:
                if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
                    continue
                sid = str(row.get("shop_id") or "")
                if not sid or sid in seen_sid:
                    continue
                seen_sid.add(sid)
                snap = service_data_service.latest(sid)
                if snap:
                    service_rows.append(snap)

        findings = self._build_findings(
            shop_id=shop_key,
            summary=summary,
            dsr_rows=dsr_rows,
            service_rows=service_rows,
            commerce=commerce,
            workbench=workbench,
            alerts=alerts,
            days=days,
        )
        findings.sort(key=lambda x: (-int(x.get("priority_score") or 0), x.get("code") or ""))
        overall = self._summarize(findings, summary, commerce)
        metrics_snapshot = {
            "days": days,
            "summary": summary,
            "commerce": commerce,
            "dsr_count": len(dsr_rows),
            "service_data_count": len(service_rows),
            "workbench_open": sum(1 for x in workbench if x.get("workflow_status") not in {"closed", "ignored"}),
            "alerts": len(alerts),
        }
        # Goal 5: diagnosis uses the same reviewed persona foundation as auto-reply/workbench.
        diagnosis_persona = self._shared_agent_context(
            shop_id=None if shop_key == "all" else shop_key,
            query=overall,
        )
        metrics_snapshot["agent_persona"] = diagnosis_persona.get("persona_summary") or "default-rules"
        metrics_snapshot["shared_persona"] = {
            "applied": bool(
                (diagnosis_persona.get("prompt") or {}).get("name")
                or diagnosis_persona.get("skills")
                or diagnosis_persona.get("memories")
            ),
            "persona_summary": diagnosis_persona.get("persona_summary") or "default-rules",
            "prompt_name": (diagnosis_persona.get("prompt") or {}).get("name"),
            "skill_names": [s.get("name") for s in (diagnosis_persona.get("skills") or [])[:8]],
            "memory_titles": [m.get("title") for m in (diagnosis_persona.get("memories") or [])[:8]],
        }
        effective_source = str(source or "rules")[:40]
        # Optional Hermes enhancement: rules remain baseline; Hermes never blocks diagnosis.
        if self._should_enhance(enhance):
            enhanced = self._hermes_enhance_diagnosis(
                shop_id=shop_key,
                findings=findings,
                metrics_snapshot=metrics_snapshot,
                summary_text=overall,
            )
            if enhanced:
                findings = enhanced.get("findings") or findings
                overall = enhanced.get("summary") or overall
                effective_source = "hybrid"
                metrics_snapshot = {
                    **metrics_snapshot,
                    "hermes_enhanced": True,
                    "hermes_notes": enhanced.get("notes"),
                    "agent_persona": enhanced.get("agent_persona")
                    or metrics_snapshot.get("agent_persona"),
                }
        with db_manager.session_scope() as session:
            row = ShopDiagnosisRun(
                shop_raw_id=shop_key,
                status="completed",
                source=effective_source,
                summary=overall,
                findings_json=_dumps(findings),
                metrics_snapshot_json=_dumps(metrics_snapshot),
                actor=str(actor or "system")[:80],
            )
            session.add(row)
            session.flush()
            result = self._diagnosis_dict(row)

        if create_actions:
            created = []
            for finding in findings:
                if not finding.get("create_action"):
                    continue
                item = self.create_action_item(
                    {
                        "shop_id": shop_key if shop_key != "all" else finding.get("shop_id"),
                        "title": finding.get("title"),
                        "description": finding.get("reason"),
                        "category": finding.get("category") or "operations",
                        "collaboration_tier": finding.get("collaboration_tier") or "human_ai",
                        "priority": finding.get("priority") or "medium",
                        "priority_score": finding.get("priority_score") or 50,
                        "suggested_action": finding.get("action"),
                        "draft_text": finding.get("draft"),
                        "evidence_json": finding.get("evidence") or [],
                        "source_type": "diagnosis",
                        # Stable semantic identity: repeated diagnosis runs must refresh the
                        # same open issue instead of multiplying workbench rows.
                        "source_id": self._diagnosis_source_id(
                            shop_key if shop_key != "all" else finding.get("shop_id"),
                            finding.get("code"),
                        ),
                    },
                    actor=actor,
                    dedupe=True,
                )
                if item:
                    created.append(item)
            result["actions_created"] = created
            result["actions_created_count"] = len(created)
        else:
            result["actions_created"] = []
            result["actions_created_count"] = 0

        # SOP 沉淀：诊断 findings → pending_review 学习提案（永不自动发布）
        should_create_proposals = (
            self._learning_enabled()
            if create_learning_proposals is None
            else bool(create_learning_proposals)
        )
        if should_create_proposals:
            try:
                proposals = self._create_learning_proposals_from_findings(
                    findings=findings,
                    shop_id=shop_key,
                    diagnosis_id=result.get("id"),
                    actor=actor,
                )
            except Exception as exc:  # fail-closed: diagnosis still succeeds
                logger.warning("diagnosis learning proposals failed: %s", exc)
                proposals = []
                result["proposals_error"] = "learning_proposals_failed"
            result["proposals_created"] = proposals
            result["proposals_created_count"] = len(proposals)
        else:
            result["proposals_created"] = []
            result["proposals_created_count"] = 0
        return result

    def list_diagnoses(
        self,
        *,
        shop_id: Optional[str] = None,
        allowed_shop_ids: Optional[Iterable[str]] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            q = session.query(ShopDiagnosisRun).order_by(ShopDiagnosisRun.created_at.desc())
            if shop_id and shop_id != "all":
                q = q.filter(ShopDiagnosisRun.shop_raw_id.in_({str(shop_id), "all"}))
            if allowed_shop_ids is not None:
                allowed = {str(x) for x in allowed_shop_ids}
                q = q.filter(
                    (ShopDiagnosisRun.shop_raw_id == "all")
                    | (ShopDiagnosisRun.shop_raw_id.in_(allowed))
                )
            rows = q.limit(min(max(int(limit), 1), 100)).all()
            return [self._diagnosis_dict(row) for row in rows]

    def latest_diagnosis(
        self,
        *,
        shop_id: str = "all",
        allowed_shop_ids: Optional[Iterable[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        items = self.list_diagnoses(shop_id=shop_id, allowed_shop_ids=allowed_shop_ids, limit=1)
        return items[0] if items else None

    @staticmethod
    def _diagnosis_source_id(shop_id: Any, finding_code: Any) -> str:
        """Return a stable identity for one semantic diagnosis issue."""
        shop_key = str(shop_id or "all").strip() or "all"
        code = str(finding_code or "unknown").strip() or "unknown"
        return f"shop:{shop_key}:finding:{code}"[:160]

    @staticmethod
    def _diagnosis_action_code(source_id: Any) -> Optional[str]:
        """Read the finding code from both legacy ``run_id:code`` and stable IDs."""
        raw = str(source_id or "").strip()
        if not raw or ":" not in raw:
            return None
        code = raw.rsplit(":", 1)[-1].strip()
        return code or None

    def create_action_item(
        self,
        data: Dict[str, Any],
        *,
        actor: str = "system",
        dedupe: bool = False,
    ) -> Optional[Dict[str, Any]]:
        title = str(data.get("title") or "").strip()
        if not title:
            raise ValueError("待办标题不能为空")
        tier = str(data.get("collaboration_tier") or "human_ai")
        if tier not in self.TIERS:
            raise ValueError("无效协作层级")
        status = str(data.get("status") or "open")
        if status not in self.STATUSES:
            raise ValueError("无效待办状态")
        priority = str(data.get("priority") or "medium")
        if priority not in self.PRIORITIES:
            raise ValueError("无效优先级")
        source_type = str(data.get("source_type") or "manual")[:40]
        source_id = str(data.get("source_id") or "").strip()[:160] or None
        actor_name = str(actor or "system")[:80]
        with db_manager.session_scope() as session:
            if dedupe and source_id:
                active = session.query(ActionItem).filter(
                    ActionItem.source_type == source_type,
                    ActionItem.status.in_(("open", "in_progress")),
                )
                if source_type == "diagnosis":
                    shop_id = str(data.get("shop_id")) if data.get("shop_id") else None
                    if shop_id:
                        active = active.filter(ActionItem.shop_raw_id == shop_id)
                    else:
                        active = active.filter(ActionItem.shop_raw_id.is_(None))
                    code = self._diagnosis_action_code(source_id)
                    candidates = active.order_by(ActionItem.updated_at.desc()).all()
                    existing = next(
                        (
                            row
                            for row in candidates
                            if row.source_id == source_id
                            or (code and self._diagnosis_action_code(row.source_id) == code)
                        ),
                        None,
                    )
                else:
                    existing = active.filter(ActionItem.source_id == source_id).first()
                if existing:
                    return self._action_dict(existing)
            row = ActionItem(
                shop_raw_id=str(data.get("shop_id")) if data.get("shop_id") else None,
                title=title[:255],
                description=str(data.get("description") or "").strip()[:12000] or None,
                category=str(data.get("category") or "operations")[:60],
                collaboration_tier=tier,
                status=status,
                priority=priority,
                priority_score=int(data.get("priority_score") or self._score_for_priority(priority)),
                suggested_action=str(data.get("suggested_action") or "").strip()[:500] or None,
                draft_text=str(data.get("draft_text") or "").strip()[:12000] or None,
                evidence_json=_dumps(data.get("evidence_json") or data.get("evidence") or []),
                source_type=source_type,
                source_id=source_id,
                assignee=str(data.get("assignee") or "").strip()[:120] or None,
                created_by=actor_name,
                updated_by=actor_name,
            )
            session.add(row)
            session.flush()
            return self._action_dict(row)

    def list_action_items(
        self,
        *,
        shop_id: Optional[str] = None,
        allowed_shop_ids: Optional[Iterable[str]] = None,
        status: Optional[str] = None,
        collaboration_tier: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            q = session.query(ActionItem)
            if shop_id and shop_id != "all":
                q = q.filter(ActionItem.shop_raw_id == str(shop_id))
            if allowed_shop_ids is not None:
                allowed = {str(x) for x in allowed_shop_ids}
                q = q.filter(
                    (ActionItem.shop_raw_id.is_(None)) | (ActionItem.shop_raw_id.in_(allowed))
                )
            if status:
                q = q.filter(ActionItem.status == str(status))
            if collaboration_tier:
                q = q.filter(ActionItem.collaboration_tier == str(collaboration_tier))
            requested_limit = min(max(int(limit), 1), 500)
            # Fetch beyond the requested page because historical diagnosis runs may
            # contain duplicate open rows that collapse to one semantic issue.
            rows = (
                q.order_by(ActionItem.priority_score.desc(), ActionItem.updated_at.desc())
                .limit(500)
                .all()
            )
            items: List[Dict[str, Any]] = []
            seen_diagnosis: set[tuple[str, str]] = set()
            for row in rows:
                item = self._action_dict(row)
                if item.get("source_type") == "diagnosis":
                    code = self._diagnosis_action_code(item.get("source_id"))
                    if code:
                        semantic_key = (str(item.get("shop_id") or "all"), code)
                        if semantic_key in seen_diagnosis:
                            continue
                        seen_diagnosis.add(semantic_key)
                items.append(item)
                if len(items) >= requested_limit:
                    break
            return items

    def update_action_item(
        self,
        action_id: int,
        data: Dict[str, Any],
        *,
        actor: str = "local-operator",
    ) -> Dict[str, Any]:
        with db_manager.session_scope() as session:
            row = session.query(ActionItem).filter(ActionItem.id == int(action_id)).first()
            if row is None:
                raise ValueError("待办不存在")
            if "title" in data and data["title"] is not None:
                title = str(data["title"]).strip()
                if not title:
                    raise ValueError("待办标题不能为空")
                row.title = title[:255]
            if "description" in data:
                row.description = str(data.get("description") or "").strip()[:12000] or None
            if "status" in data and data["status"] is not None:
                status = str(data["status"])
                if status not in self.STATUSES:
                    raise ValueError("无效待办状态")
                row.status = status
                row.resolved_at = datetime.now() if status in {"done", "dismissed"} else None
            if "collaboration_tier" in data and data["collaboration_tier"] is not None:
                tier = str(data["collaboration_tier"])
                if tier not in self.TIERS:
                    raise ValueError("无效协作层级")
                row.collaboration_tier = tier
            if "priority" in data and data["priority"] is not None:
                priority = str(data["priority"])
                if priority not in self.PRIORITIES:
                    raise ValueError("无效优先级")
                row.priority = priority
                row.priority_score = int(data.get("priority_score") or self._score_for_priority(priority))
            elif "priority_score" in data and data["priority_score"] is not None:
                row.priority_score = int(data["priority_score"])
            if "suggested_action" in data:
                row.suggested_action = str(data.get("suggested_action") or "").strip()[:500] or None
            if "draft_text" in data:
                row.draft_text = str(data.get("draft_text") or "").strip()[:12000] or None
            if "assignee" in data:
                row.assignee = str(data.get("assignee") or "").strip()[:120] or None
            row.updated_by = str(actor or "local-operator")[:80]
            session.flush()
            return self._action_dict(row)

    def suggest_work_item(self, item: Dict[str, Any], *, enhance: Optional[bool] = None) -> Dict[str, Any]:
        """Generate handling suggestion for a workbench item (rules first, Hermes optional)."""
        resource = str(item.get("resource_type") or "")
        title = str(item.get("title") or item.get("external_id") or "售后事项")
        reason = str(item.get("reason") or "未标注原因")
        priority = str(item.get("priority") or "normal")
        score = int(item.get("priority_score") or 0)
        evidence_required = bool(item.get("evidence_required"))
        punished = bool(item.get("punished"))
        deadline = item.get("deadline_at")

        if resource in {"appeal", "reconsideration"} or punished or score >= 100:
            tier = "human_ai"
            risk = "high"
            category = "平台申诉/复议" if resource in {"appeal", "reconsideration"} else "高风险售后"
        elif evidence_required or score >= 60 or resource == "ticket":
            tier = "semi_auto"
            risk = "medium"
            category = "需确认处理"
        else:
            tier = "semi_auto" if resource == "after_sales" else "human_ai"
            risk = "low" if score < 25 else "medium"
            category = "常规售后" if resource == "after_sales" else "常规工单"

        next_action = {
            "after_sales": "核对订单与售后事实，完善举证后按草稿在官方页提交",
            "ticket": "阅读工单原文，用知识库口径起草回复并人工确认后提交",
            "appeal": "汇总驳回点与证据，生成申诉草稿，人工复核后提交",
            "reconsideration": "针对原驳回原因补充新证据，人工复核后提交复议",
        }.get(resource, "人工复核后处理")

        # 草稿只放"可直接发给买家的话术"；分类/风险/下一步等内部分析
        # 保留在 suggestion 其余字段，由工作台的分诊横幅与概览区展示。
        if resource == "after_sales":
            type_name = str(item.get("type_name") or "")
            if "退货退款" in type_name:
                draft = "亲，已收到您的退货退款申请～请按页面提示寄回商品，我们收到货核实后会尽快为您办理退款，请您放心～"
            elif "退款" in type_name or "退款" in reason:
                draft = "亲，已收到您的退款申请～我们正在为您核实，会尽快为您处理，款项将原路退回，请您留意～"
            else:
                draft = "亲，已收到您的反馈～我们会尽快为您核实处理，请您稍候～"
        elif resource == "ticket":
            draft = "您好，已收到平台工单，我们会尽快核实处理并按时回复，请您留意工单进度～"
        else:
            draft = "您好，已收到您的申诉/复议申请，我们会尽快核实并补充材料，请您稍候～"
        suggestion = {
            "category": category,
            "risk_level": risk,
            "collaboration_tier": tier,
            "collaboration_tier_label": self._tier_label(tier),
            "priority": priority,
            "priority_score": score,
            "next_action": next_action,
            "draft_text": draft,
            "internal_note": (
                f"规则引擎建议（{category} · 风险 {risk}）。高风险事项必须人工拍板；"
                "草稿仅为买家话术，平台提交由人工在官方页完成。"
            ),
            "evidence_focus": [e.get("label") for e in (item.get("evidence_checklist") or []) if isinstance(e, dict)],
            "auto_executable": False,
            "requires_human_confirmation": tier != "auto",
            "generated_by": "rules",
            "generated_at": datetime.now().isoformat(),
        }
        # Goal 5: workbench shares reviewed prompt/skill/memory with auto-reply.
        agent_context = self._shared_agent_context(
            shop_id=item.get("shop_id") or item.get("shop_raw_id"),
            buyer_uid=item.get("buyer_uid") or item.get("buyer_id"),
            query=" ".join(
                str(x)
                for x in (
                    title,
                    reason,
                    resource,
                    item.get("draft_text"),
                    item.get("internal_note"),
                )
                if x
            ),
        )
        from database.agent_context import apply_persona_to_workbench_suggestion

        suggestion = apply_persona_to_workbench_suggestion(suggestion, agent_context)
        if self._should_enhance(enhance):
            hermes_suggestion = self._hermes_enhance_work_item(item, suggestion, agent_context=agent_context)
            if hermes_suggestion:
                suggestion = hermes_suggestion
        return suggestion

    def apply_work_item_suggestion(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        actor: str = "local-operator",
        accept_draft: bool = True,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        item = commerce_service.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        suggestion = self.suggest_work_item(item, enhance=enhance)
        payload: Dict[str, Any] = {
            "workflow_status": item.get("workflow_status") or "new",
            "priority_override": item.get("priority_override"),
            "assignee": item.get("assignee"),
            "next_action": suggestion["next_action"],
            "internal_note": suggestion["internal_note"],
            "evidence_checklist": item.get("evidence_checklist") or [],
            "ai_suggestion": suggestion,
            "collaboration_tier": suggestion["collaboration_tier"],
        }
        if accept_draft or not str(item.get("draft_text") or "").strip():
            payload["draft_text"] = suggestion["draft_text"]
            if payload["workflow_status"] in {None, "", "new"}:
                payload["workflow_status"] = "draft_ready"
        else:
            payload["draft_text"] = item.get("draft_text")
        saved = commerce_service.save_work_item(
            shop_id, resource_type, external_id, payload, actor=actor,
        )
        # also open a semi-auto action item for tracking
        self.create_action_item(
            {
                "shop_id": shop_id,
                "title": f"处理{resource_type}:{external_id}",
                "description": suggestion.get("category"),
                "category": "workbench",
                "collaboration_tier": suggestion["collaboration_tier"],
                "priority": suggestion.get("priority") or "medium",
                "priority_score": suggestion.get("priority_score") or 50,
                "suggested_action": suggestion.get("next_action"),
                "draft_text": suggestion.get("draft_text"),
                "source_type": "workbench",
                "source_id": f"{shop_id}:{resource_type}:{external_id}",
                "evidence_json": suggestion.get("evidence_focus") or [],
            },
            actor=actor,
            dedupe=True,
        )
        saved["ai_suggestion"] = suggestion
        return saved

    # Allowed internal step kinds / tools for governed execution plans.
    EXEC_STEP_KINDS = {"verify", "draft", "review", "handoff", "record_result", "learn"}
    EXEC_STEP_OWNERS = {"agent", "human"}
    EXEC_STEP_TOOLS = {
        "internal_check",
        "draft",
        "official_handoff",
        "result_backfill",
        "learning_proposal",
    }
    EXEC_STEP_STATUSES = {"pending", "active", "done", "skipped", "blocked"}
    EXEC_STEP_STATUS_LABELS = {
        "pending": "待开始",
        "active": "进行中",
        "done": "已完成",
        "skipped": "已跳过",
        "blocked": "阻塞",
    }
    EXEC_RUNTIME_EVENTS = {
        "plan_created",
        "draft_ready",
        "handoff_confirmed",
        "result_recorded",
        "learning_captured",
        "manual_advance",
    }

    def plan_work_item_execution(
        self,
        item: Dict[str, Any],
        *,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Build a governed multi-step execution plan (rules first, Hermes optional).

        Never mutates PDD platform state and never auto-publishes learning.
        Steps stay internal: verify → draft → human review → official handoff → result backfill.
        """
        suggestion = self.suggest_work_item(item, enhance=enhance)
        tier = str(suggestion.get("collaboration_tier") or "semi_auto")
        if tier not in self.TIERS:
            tier = "semi_auto"
        resource = str(item.get("resource_type") or "after_sales")
        external_id = str(item.get("external_id") or "")
        title = str(item.get("title") or external_id or "处理事项")
        evidence = [
            str(e)[:200]
            for e in (suggestion.get("evidence_focus") or [])
            if str(e).strip()
        ][:20]
        if not evidence:
            evidence = [
                str(e.get("label") or e.get("key") or "")[:200]
                for e in (item.get("evidence_checklist") or [])
                if isinstance(e, dict) and str(e.get("label") or e.get("key") or "").strip()
            ][:20]

        steps: List[Dict[str, Any]] = [
            {
                "id": "verify",
                "title": "核验订单/售后事实与举证",
                "kind": "verify",
                "owner": "agent",
                "detail": (
                    f"核对 {resource}:{external_id} 的订单事实、原因「{item.get('reason') or '未标注'}」、"
                    f"时限与平台状态；对照举证清单。"
                ),
                "tool": "internal_check",
                "requires_confirmation": False,
            },
            {
                "id": "draft",
                "title": "生成处理草稿与内部备注",
                "kind": "draft",
                "owner": "agent",
                "detail": str(suggestion.get("next_action") or "完善草稿")[:2000],
                "tool": "draft",
                "requires_confirmation": False,
            },
            {
                "id": "review",
                "title": "人工审核草稿与风险",
                "kind": "review",
                "owner": "human",
                "detail": (
                    f"协作层级 {self._tier_label(tier)}；"
                    f"风险 {suggestion.get('risk_level') or '—'}。"
                    "确认后进入官方页提交，系统不会自动写平台。"
                ),
                "tool": "draft",
                "requires_confirmation": True,
            },
            {
                "id": "handoff",
                "title": "官方后台人工提交",
                "kind": "handoff",
                "owner": "human",
                "detail": "安全预览 → 确认交接 → 在官方后台人工提交。永不自动提交平台。",
                "tool": "official_handoff",
                "requires_confirmation": True,
            },
            {
                "id": "record_result",
                "title": "回填官方处理结果",
                "kind": "record_result",
                "owner": "human",
                "detail": "提交后在系统内记录结果与关闭状态，便于审计与复盘。",
                "tool": "result_backfill",
                "requires_confirmation": True,
            },
            {
                "id": "learn",
                "title": "沉淀学习提案（可选）",
                "kind": "learn",
                "owner": "agent",
                "detail": "确认/纠正后可生成 pending_review 提案与禁用态记忆候选；须人工审核发布/启用。",
                "tool": "learning_proposal",
                "requires_confirmation": True,
            },
        ]
        if tier == "human_ai":
            steps[0]["requires_confirmation"] = True
            steps[0]["owner"] = "human"
            steps[1]["requires_confirmation"] = True

        plan: Dict[str, Any] = {
            "plan_kind": "workbench_execution",
            "objective": f"半自动处理：{title}",
            "summary": (
                f"{suggestion.get('category') or '处理计划'} · {self._tier_label(tier)} · "
                f"生成源 {suggestion.get('generated_by') or 'rules'}"
            ),
            "collaboration_tier": tier,
            "collaboration_tier_label": self._tier_label(tier),
            "risk_level": suggestion.get("risk_level"),
            "category": suggestion.get("category"),
            "next_operator_action": suggestion.get("next_action"),
            "draft_text": suggestion.get("draft_text"),
            "internal_note": suggestion.get("internal_note"),
            "evidence_focus": evidence,
            "steps": steps,
            "auto_executable": False,
            "platform_auto_submit": False,
            "proposal_only_learning": True,
            "requires_human_confirmation": True,
            "generated_by": "rules",
            "generated_at": datetime.now().isoformat(),
            "shared_persona": suggestion.get("shared_persona"),
            "ai_suggestion": suggestion,
            "source_item": {
                "shop_id": item.get("shop_id") or item.get("shop_raw_id"),
                "resource_type": resource,
                "external_id": external_id,
                "workflow_status": item.get("workflow_status"),
                "title": title,
            },
        }

        agent_context = self._shared_agent_context(
            shop_id=item.get("shop_id") or item.get("shop_raw_id"),
            buyer_uid=item.get("buyer_uid") or item.get("buyer_id"),
            query=" ".join(
                str(x)
                for x in (
                    title,
                    item.get("reason"),
                    resource,
                    suggestion.get("draft_text"),
                    suggestion.get("next_action"),
                )
                if x
            ),
            record_hits=True,
            hit_surface="workbench_execution",
        )
        runtime_hits = agent_context.get("runtime_hits") if isinstance(agent_context, dict) else None
        if isinstance(runtime_hits, dict) and runtime_hits.get("skills"):
            plan["runtime_hits"] = runtime_hits
            persona = plan.get("shared_persona") if isinstance(plan.get("shared_persona"), dict) else {}
            if persona:
                persona = dict(persona)
                persona["runtime_hits"] = {
                    "surface": runtime_hits.get("surface"),
                    "skill_count": len(runtime_hits.get("skills") or []),
                    "memory_count": len(runtime_hits.get("memories") or []),
                    "skill_names": [s.get("name") for s in (runtime_hits.get("skills") or [])[:8]],
                    "memory_titles": [m.get("title") for m in (runtime_hits.get("memories") or [])[:8]],
                    "recorded": bool(runtime_hits.get("recorded")),
                }
                plan["shared_persona"] = persona
            # annotate verify step with hit feedback (operator-visible, no platform effect)
            hit_names = [s.get("name") for s in (runtime_hits.get("skills") or []) if s.get("name")]
            mem_titles = [m.get("title") for m in (runtime_hits.get("memories") or []) if m.get("title")]
            if hit_names or mem_titles:
                steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
                for step in steps:
                    if not isinstance(step, dict):
                        continue
                    if step.get("kind") == "verify":
                        extras = []
                        if hit_names:
                            extras.append("命中 Skill：" + "、".join(str(x) for x in hit_names[:5]))
                        if mem_titles:
                            extras.append("命中记忆：" + "、".join(str(x) for x in mem_titles[:5]))
                        detail = str(step.get("detail") or "").rstrip()
                        add = "；".join(extras)
                        if add and add not in detail:
                            step["detail"] = (detail + " " + add).strip()[:2000]
                        step["runtime_hits"] = {
                            "skill_names": hit_names[:8],
                            "memory_titles": mem_titles[:8],
                        }
                        break
                plan["steps"] = steps
        if self._should_enhance(enhance):
            hermes_plan = self._hermes_plan_work_item(
                item,
                plan,
                agent_context=agent_context,
            )
            if hermes_plan:
                plan = hermes_plan
                if isinstance(runtime_hits, dict):
                    plan.setdefault("runtime_hits", runtime_hits)
        plan = self._normalize_execution_plan(plan, fallback_suggestion=suggestion)
        return self._decorate_execution_plan_runtime(
            plan,
            item=item,
            event="plan_created",
            actor="system",
        )

    def apply_work_item_execution_plan(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        actor: str = "local-operator",
        accept_draft: bool = True,
        enhance: Optional[bool] = None,
        seed_draft: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Generate execution plan and optionally apply draft to work item (internal only).

        seed_draft=False keeps draft_text untouched so a later agent draft step can
        truly generate it (used by run-until-human pipelines).
        """
        item = commerce_service.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        plan = self.plan_work_item_execution(item, enhance=enhance)
        suggestion = plan.get("ai_suggestion") if isinstance(plan.get("ai_suggestion"), dict) else {}
        if not suggestion:
            suggestion = self.suggest_work_item(item, enhance=enhance)
            plan["ai_suggestion"] = suggestion

        payload: Dict[str, Any] = {
            "workflow_status": item.get("workflow_status") or "new",
            "priority_override": item.get("priority_override"),
            "assignee": item.get("assignee"),
            "next_action": plan.get("next_operator_action") or suggestion.get("next_action"),
            "internal_note": plan.get("internal_note") or suggestion.get("internal_note"),
            "evidence_checklist": item.get("evidence_checklist") or [],
            "ai_suggestion": {
                **suggestion,
                "execution_plan": self._execution_plan_persist_payload(plan, suggestion),
            },
            "collaboration_tier": plan.get("collaboration_tier") or suggestion.get("collaboration_tier"),
        }
        draft = plan.get("draft_text") or suggestion.get("draft_text")
        should_seed = bool(accept_draft) if seed_draft is None else bool(seed_draft)
        if should_seed and (accept_draft or not str(item.get("draft_text") or "").strip()):
            payload["draft_text"] = draft
            if payload["workflow_status"] in {None, "", "new"} and draft:
                payload["workflow_status"] = "draft_ready"
        else:
            payload["draft_text"] = item.get("draft_text")

        saved = commerce_service.save_work_item(
            shop_id, resource_type, external_id, payload, actor=actor,
        )
        # Re-decorate against the saved item so seeded draft/workflow correctly
        # advance step status (without treating unapplied plan draft as done).
        decorate_event = "draft_ready" if (
            should_seed and bool(str(saved.get("draft_text") or payload.get("draft_text") or "").strip())
        ) else "plan_created"
        plan = self._decorate_execution_plan_runtime(
            plan,
            item=saved,
            event=decorate_event,
            actor=actor,
        )
        nested = self._execution_plan_persist_payload(plan, payload.get("ai_suggestion") or suggestion)
        next_suggestion = {
            **(payload.get("ai_suggestion") if isinstance(payload.get("ai_suggestion"), dict) else suggestion),
            "execution_plan": nested,
        }
        try:
            saved = commerce_service.save_work_item(
                shop_id,
                resource_type,
                external_id,
                {
                    "workflow_status": saved.get("workflow_status") or payload.get("workflow_status") or "new",
                    "priority_override": saved.get("priority_override"),
                    "assignee": saved.get("assignee"),
                    "next_action": saved.get("next_action") or plan.get("next_operator_action"),
                    "draft_text": saved.get("draft_text"),
                    "internal_note": saved.get("internal_note"),
                    "evidence_checklist": saved.get("evidence_checklist") or [],
                    "collaboration_tier": saved.get("collaboration_tier")
                    or plan.get("collaboration_tier")
                    or suggestion.get("collaboration_tier"),
                    "ai_suggestion": next_suggestion,
                },
                actor=actor,
            )
        except Exception as exc:
            logger.debug("re-persist decorated execution plan skipped: %s", exc)
            saved = dict(saved)
            saved["ai_suggestion"] = next_suggestion
        self.create_action_item(
            {
                "shop_id": shop_id,
                "title": f"执行计划 {resource_type}:{external_id}",
                "description": plan.get("summary") or suggestion.get("category"),
                "category": "workbench_execution",
                "collaboration_tier": plan.get("collaboration_tier") or "semi_auto",
                "priority": suggestion.get("priority") or "medium",
                "priority_score": suggestion.get("priority_score") or 50,
                "suggested_action": plan.get("next_operator_action") or suggestion.get("next_action"),
                "draft_text": draft,
                "source_type": "workbench_execution",
                "source_id": f"{shop_id}:{resource_type}:{external_id}",
                "evidence_json": plan.get("evidence_focus") or suggestion.get("evidence_focus") or [],
            },
            actor=actor,
            dedupe=True,
        )
        saved["ai_suggestion"] = next_suggestion
        saved["execution_plan"] = plan
        return saved

    def _hermes_plan_work_item(
        self,
        item: Dict[str, Any],
        base_plan: Dict[str, Any],
        *,
        agent_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        try:
            client = self._hermes_client()
            payload = client.plan_governed_execution(
                item={
                    "shop_id": item.get("shop_id") or item.get("shop_raw_id"),
                    "resource_type": item.get("resource_type"),
                    "external_id": item.get("external_id"),
                    "title": item.get("title"),
                    "reason": item.get("reason"),
                    "priority": item.get("priority"),
                    "priority_score": item.get("priority_score"),
                    "workflow_status": item.get("workflow_status"),
                    "deadline_at": item.get("deadline_at"),
                    "evidence_required": item.get("evidence_required"),
                    "punished": item.get("punished"),
                },
                base_plan={
                    "summary": base_plan.get("summary"),
                    "objective": base_plan.get("objective"),
                    "collaboration_tier": base_plan.get("collaboration_tier"),
                    "next_operator_action": base_plan.get("next_operator_action"),
                    "draft_text": base_plan.get("draft_text"),
                    "internal_note": base_plan.get("internal_note"),
                    "evidence_focus": base_plan.get("evidence_focus"),
                    "steps": base_plan.get("steps"),
                },
                agent_context=agent_context or {},
            )
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        merged = dict(base_plan)
        for key in ("summary", "objective", "next_operator_action", "draft_text", "internal_note"):
            value = payload.get(key)
            if value not in (None, ""):
                limit = 12000 if key in {"draft_text", "internal_note"} else 2000
                merged[key] = str(value)[:limit]
        tier = str(payload.get("collaboration_tier") or "").strip()
        if tier in self.TIERS:
            if base_plan.get("collaboration_tier") == "human_ai" and tier == "auto":
                tier = "human_ai"
            merged["collaboration_tier"] = tier
            merged["collaboration_tier_label"] = self._tier_label(tier)
        focus = payload.get("evidence_focus")
        if isinstance(focus, list):
            merged["evidence_focus"] = [str(x)[:200] for x in focus if str(x).strip()][:20]
        steps = payload.get("steps")
        if isinstance(steps, list) and steps:
            normalized_steps = []
            for idx, step in enumerate(steps[:12]):
                if not isinstance(step, dict):
                    continue
                kind = str(step.get("kind") or "verify").strip()
                if kind not in self.EXEC_STEP_KINDS:
                    kind = "verify"
                owner = str(step.get("owner") or "human").strip()
                if owner not in self.EXEC_STEP_OWNERS:
                    owner = "human"
                tool = str(step.get("tool") or "internal_check").strip()
                if tool not in self.EXEC_STEP_TOOLS:
                    tool = "internal_check"
                # Hard law: platform handoff / result always human-owned.
                if kind in {"handoff", "record_result", "review"} or tool in {
                    "official_handoff",
                    "result_backfill",
                }:
                    owner = "human"
                requires = bool(step.get("requires_confirmation"))
                if owner == "human" or kind in {"handoff", "record_result", "review", "learn"}:
                    requires = True
                normalized_steps.append(
                    {
                        "id": str(step.get("id") or f"step_{idx+1}")[:80],
                        "title": str(step.get("title") or kind)[:200],
                        "kind": kind,
                        "owner": owner,
                        "detail": str(step.get("detail") or "")[:2000],
                        "tool": tool,
                        "requires_confirmation": requires,
                    }
                )
            if normalized_steps:
                merged["steps"] = normalized_steps
        merged["auto_executable"] = False
        merged["platform_auto_submit"] = False
        merged["proposal_only_learning"] = True
        merged["requires_human_confirmation"] = True
        merged["generated_by"] = "hybrid"
        merged["generated_at"] = datetime.now().isoformat()
        if isinstance(base_plan.get("shared_persona"), dict):
            merged["shared_persona"] = base_plan.get("shared_persona")
        elif agent_context:
            merged["shared_persona"] = {
                "applied": True,
                "persona_summary": agent_context.get("persona_summary"),
                "source": "hermes_context",
            }
        if isinstance(base_plan.get("ai_suggestion"), dict):
            merged["ai_suggestion"] = base_plan.get("ai_suggestion")
        if isinstance(base_plan.get("source_item"), dict):
            merged["source_item"] = base_plan.get("source_item")
        return merged

    def _normalize_execution_plan(
        self,
        plan: Dict[str, Any],
        *,
        fallback_suggestion: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        out = dict(plan or {})
        tier = str(out.get("collaboration_tier") or "semi_auto")
        if tier not in self.TIERS:
            tier = "semi_auto"
        out["collaboration_tier"] = tier
        out["collaboration_tier_label"] = self._tier_label(tier)
        out["auto_executable"] = False
        out["platform_auto_submit"] = False
        out["proposal_only_learning"] = True
        out["requires_human_confirmation"] = True
        out["plan_kind"] = out.get("plan_kind") or "workbench_execution"
        if not isinstance(out.get("runtime_hits"), dict):
            out.pop("runtime_hits", None)
        if not out.get("generated_by"):
            out["generated_by"] = "rules"
        if not out.get("generated_at"):
            out["generated_at"] = datetime.now().isoformat()
        steps = out.get("steps") if isinstance(out.get("steps"), list) else []
        clean_steps: List[Dict[str, Any]] = []
        for idx, step in enumerate(steps[:12]):
            if not isinstance(step, dict):
                continue
            kind = str(step.get("kind") or "verify")
            if kind not in self.EXEC_STEP_KINDS:
                kind = "verify"
            owner = str(step.get("owner") or "human")
            if owner not in self.EXEC_STEP_OWNERS:
                owner = "human"
            tool = str(step.get("tool") or "internal_check")
            if tool not in self.EXEC_STEP_TOOLS:
                tool = "internal_check"
            if kind in {"handoff", "record_result", "review"} or tool in {
                "official_handoff",
                "result_backfill",
            }:
                owner = "human"
            requires = bool(step.get("requires_confirmation")) or owner == "human"
            status = str(step.get("status") or "pending").strip()
            if status not in self.EXEC_STEP_STATUSES:
                status = "pending"
            clean = {
                "id": str(step.get("id") or f"step_{idx+1}")[:80],
                "title": str(step.get("title") or kind)[:200],
                "kind": kind,
                "owner": owner,
                "detail": str(step.get("detail") or "")[:2000],
                "tool": tool,
                "requires_confirmation": requires,
                "status": status,
                "status_label": self.EXEC_STEP_STATUS_LABELS.get(status, status),
            }
            if step.get("completed_at"):
                clean["completed_at"] = str(step.get("completed_at"))[:40]
            if step.get("completed_by"):
                clean["completed_by"] = str(step.get("completed_by"))[:80]
            if step.get("completion_note"):
                clean["completion_note"] = str(step.get("completion_note"))[:500]
            if isinstance(step.get("runtime_hits"), dict):
                clean["runtime_hits"] = step.get("runtime_hits")
            clean_steps.append(clean)
        if not clean_steps and fallback_suggestion:
            # safety: always have at least human review + handoff
            clean_steps = [
                {
                    "id": "review",
                    "title": "人工审核",
                    "kind": "review",
                    "owner": "human",
                    "detail": str(fallback_suggestion.get("next_action") or "审核草稿"),
                    "tool": "draft",
                    "requires_confirmation": True,
                },
                {
                    "id": "handoff",
                    "title": "官方后台人工提交",
                    "kind": "handoff",
                    "owner": "human",
                    "detail": "永不自动提交平台",
                    "tool": "official_handoff",
                    "requires_confirmation": True,
                },
            ]
        out["steps"] = clean_steps
        return out

    def enhance_daily_report_markdown(
        self,
        base_content: str,
        *,
        diagnosis: Optional[Dict[str, Any]] = None,
        actions: Optional[List[Dict[str, Any]]] = None,
    ) -> str:
        lines = [base_content.rstrip(), "", "## 诊断与行动", ""]
        if diagnosis:
            lines.append(f"- 诊断摘要：{diagnosis.get('summary') or '暂无'}")
            findings = diagnosis.get("findings") or []
            if findings:
                lines.append("- 主要问题：")
                for finding in findings[:8]:
                    lines.append(
                        f"  - [{finding.get('priority')}] {finding.get('title')} → {finding.get('action')}"
                    )
            else:
                lines.append("- 未发现需立即处理的异常信号。")
        else:
            lines.append("- 尚未生成诊断；可在概览页点击「运行诊断」。")
        open_actions = [a for a in (actions or []) if a.get("status") in {"open", "in_progress"}]
        lines.append("")
        lines.append("### 待办")
        if open_actions:
            for action in open_actions[:12]:
                lines.append(
                    f"- [{self._tier_label(action.get('collaboration_tier'))}] "
                    f"{action.get('title')}（{action.get('priority')}）"
                    f"{' — ' + action['suggested_action'] if action.get('suggested_action') else ''}"
                )
        else:
            lines.append("- 当前无未完成待办。")
        lines.append("")
        lines.append("> 协作原则：自动仅处理低风险重复动作；半自动需一键确认；高风险永远人工+AI建议。")
        lines.append("")
        return "\n".join(lines)

    def _build_findings(
        self,
        *,
        shop_id: str,
        summary: Dict[str, Any],
        dsr_rows: List[Dict[str, Any]],
        service_rows: List[Dict[str, Any]],
        commerce: Dict[str, Any],
        workbench: List[Dict[str, Any]],
        alerts: List[Dict[str, Any]],
        days: int,
    ) -> List[Dict[str, Any]]:
        findings: List[Dict[str, Any]] = []
        inbound = int(summary.get("inbound") or 0)
        failed = int(summary.get("failed") or 0)
        transfer = int(summary.get("transferred") or 0)
        failure_rate = summary.get("failure_rate")
        transfer_rate = summary.get("transfer_rate")
        three_min = summary.get("three_min_rate")
        reply_rate = summary.get("reply_rate")

        if inbound == 0:
            findings.append({
                "code": "no_inbound",
                "title": "近窗口无买家消息",
                "category": "connection",
                "priority": "medium",
                "priority_score": 40,
                "collaboration_tier": "human_ai",
                "reason": f"最近 {days} 天未记录到入站消息，可能是自动化未启动、账号离线或店铺暂无咨询。",
                "action": "检查店铺账号在线状态与自动回复 runtime，必要时重新登录 Cookie。",
                "draft": "检查连接与 Cookie，确认自动回复已启动。",
                "create_action": True,
                "evidence": [{"kind": "summary", "inbound": inbound}],
            })
        if failed > 0 or (failure_rate is not None and failure_rate >= 5):
            findings.append({
                "code": "reply_failures",
                "title": "自动回复失败偏高",
                "category": "auto_reply",
                "priority": "high" if (failure_rate or 0) >= 10 or failed >= 5 else "medium",
                "priority_score": 90 if (failure_rate or 0) >= 10 else 70,
                "collaboration_tier": "semi_auto",
                "reason": f"失败 {failed} 条，失败率 {failure_rate if failure_rate is not None else '—'}%。",
                "action": "查看失败会话与 LLM/知识可用性，补齐 fail-closed 转人工策略。",
                "draft": "排查失败样本，修复连接/模型/知识命中后回归验证。",
                "create_action": True,
                "evidence": [{"failed": failed, "failure_rate": failure_rate}],
            })
        if transfer > 0 and (transfer_rate or 0) >= 20:
            findings.append({
                "code": "high_transfer",
                "title": "转人工占比偏高",
                "category": "knowledge",
                "priority": "medium",
                "priority_score": 55,
                "collaboration_tier": "semi_auto",
                "reason": f"转人工 {transfer} 条，占比 {transfer_rate}%。高频问题可能缺知识或话术。",
                "action": "导出高频转人工问题，沉淀客服知识或 Skill 提案。",
                "draft": "针对转人工 Top 问题补充知识与触发 Skill。",
                "create_action": True,
                "evidence": [{"transferred": transfer, "transfer_rate": transfer_rate}],
            })
        if three_min is not None and three_min < 80 and inbound >= 5:
            findings.append({
                "code": "slow_reply",
                "title": "本地 3 分钟回复率偏低",
                "category": "service_sla",
                "priority": "high",
                "priority_score": 80,
                "collaboration_tier": "semi_auto",
                "reason": f"本地口径 3 分钟回复率 {three_min}%（非官方分，勿混口径）。",
                "action": "优化关键词/自动回复覆盖，缩短排队与模型超时。",
                "draft": "提升常见问自动命中，降低慢回复会话。",
                "create_action": True,
                "evidence": [{"three_min_rate": three_min, "reply_rate": reply_rate}],
            })

        open_wb = [x for x in workbench if x.get("workflow_status") not in {"closed", "ignored"}]
        urgent_wb = [x for x in open_wb if x.get("priority") in {"urgent", "high"} or int(x.get("priority_score") or 0) >= 60]
        if urgent_wb:
            findings.append({
                "code": "urgent_workbench",
                "title": f"有 {len(urgent_wb)} 条高优先级售后/工单待处理",
                "category": "aftersales",
                "priority": "urgent" if any(x.get("priority") == "urgent" for x in urgent_wb) else "high",
                "priority_score": 100 if any(x.get("priority") == "urgent" for x in urgent_wb) else 85,
                "collaboration_tier": "human_ai",
                "reason": "高优先级单据超时或需举证/申诉，默认人工+AI 建议，不自动提交平台。",
                "action": "进入售后处理台，生成 AI 草稿并人工确认后到官方页提交。",
                "draft": "优先处理临期/处罚/举证类单据。",
                "create_action": True,
                "evidence": [
                    {
                        "external_id": x.get("external_id"),
                        "resource_type": x.get("resource_type"),
                        "priority": x.get("priority"),
                    }
                    for x in urgent_wb[:10]
                ],
            })
        aftersales_count = int(commerce.get("after_sales") or commerce.get("aftersales") or 0)
        tickets = int(commerce.get("tickets") or commerce.get("work_orders") or 0)
        appeals = int(commerce.get("appeals") or 0)
        if aftersales_count + tickets + appeals == 0:
            findings.append({
                "code": "commerce_empty",
                "title": "交易售后数据待同步",
                "category": "sync",
                "priority": "normal",
                "priority_score": 25,
                "collaboration_tier": "semi_auto",
                "reason": "订单/售后/工单/申诉本地库为空或未接入，看板只能展示待接入状态。",
                "action": "在订单中心与售后中心执行安全同步，确认 Cookie 有效。",
                "draft": "同步交易售后四类数据并核对最近同步时间。",
                "create_action": True,
                "evidence": [{"commerce": commerce}],
            })

        if not dsr_rows:
            findings.append({
                "code": "dsr_missing",
                "title": "店铺质量/DSR 待接入",
                "category": "quality",
                "priority": "normal",
                "priority_score": 20,
                "collaboration_tier": "semi_auto",
                "reason": "尚无真实质量快照；系统不会伪造官方分。",
                "action": "执行 DSR/质量同步；同步失败时保持「待接入」展示。",
                "draft": "同步店铺质量快照，官方与本地口径分区展示。",
                "create_action": False,
                "evidence": [],
            })
        else:
            for row in dsr_rows:
                service = row.get("service_score")
                logistics = row.get("logistics_score")
                if service is not None and float(service) < 4.6:
                    findings.append({
                        "code": f"service_score_low:{row.get('shop_id')}",
                        "shop_id": row.get("shop_id"),
                        "title": f"服务分偏低（{service}）",
                        "category": "quality",
                        "priority": "high",
                        "priority_score": 75,
                        "collaboration_tier": "human_ai",
                        "reason": "经典 DSR 服务分低于 4.6（有源展示，非估算）。",
                        "action": "复盘差评与慢回复会话，优化客服话术与响应时效。",
                        "draft": "针对服务差评样本制定改进清单。",
                        "create_action": True,
                        "evidence": [{"shop_id": row.get("shop_id"), "service_score": service}],
                    })
                if logistics is not None and float(logistics) < 4.6:
                    findings.append({
                        "code": f"logistics_score_low:{row.get('shop_id')}",
                        "shop_id": row.get("shop_id"),
                        "title": f"物流分偏低（{logistics}）",
                        "category": "quality",
                        "priority": "high",
                        "priority_score": 72,
                        "collaboration_tier": "human_ai",
                        "reason": "经典 DSR 物流分低于 4.6。",
                        "action": "核对发货时效、揽收异常与物流异常售后。",
                        "draft": "梳理延迟发货与物流异常订单。",
                        "create_action": True,
                        "evidence": [{"shop_id": row.get("shop_id"), "logistics_score": logistics}],
                    })

        # ---------- 官方「服务数据」（拼多多商家后台官方口径，优先级高于本地过程指标） ----------
        if not service_rows:
            findings.append({
                "code": "service_data_missing",
                "title": "官方服务数据待同步",
                "category": "sync",
                "priority": "normal",
                "priority_score": 30,
                "collaboration_tier": "semi_auto",
                "reason": "尚未采集拼多多商家后台「服务数据」，3 分钟回复率等考核指标无官方口径。",
                "action": "在数据洞察-服务数据页点击「立即同步官方服务数据」。",
                "draft": "同步官方服务数据后，诊断与日报将采用官方口径。",
                "create_action": False,
                "evidence": [],
            })
        for snap in service_rows:
            ov = snap.get("overview") or {}
            ss = snap.get("serve_score") or {}
            ms = snap.get("mall_score") or {}
            sid = snap.get("shop_id") or shop_id
            rate3 = ov.get("manu_reply_rate_3min")
            thr = ov.get("reply_rate_3min_threshold")
            if rate3 is not None and thr is not None and rate3 < thr:
                findings.append({
                    "code": f"official_3min_below:{sid}",
                    "shop_id": sid,
                    "title": f"官方3分钟回复率未达标（{rate3}% < {thr}%）",
                    "category": "service_sla",
                    "priority": "urgent",
                    "priority_score": 98,
                    "collaboration_tier": "semi_auto",
                    "reason": f"拼多多官方口径 3 分钟人工回复率 {rate3}%，低于考核线 {thr}%，会影响店铺权重与服务体验分。",
                    "action": "核查排班与自动回复覆盖率，确保买家消息 3 分钟内有人工响应；高峰时段加人。",
                    "draft": "优先补齐未达标时段的响应能力。",
                    "create_action": True,
                    "evidence": [{"shop_id": sid, "manu_reply_rate_3min": rate3, "threshold": thr}],
                })
            serv_score = ss.get("cstmr_serv_score")
            jcfw = ss.get("jcfw_lm_score")
            if (serv_score is not None and serv_score < 3.0) or (jcfw is not None and jcfw < 3.0):
                low_dim = "基础服务" if (jcfw is not None and jcfw < 3.0) else "客服体验"
                low_val = jcfw if (jcfw is not None and jcfw < 3.0) else serv_score
                findings.append({
                    "code": f"serve_score_low:{sid}",
                    "shop_id": sid,
                    "title": f"服务体验分偏低（{low_dim} {low_val}）",
                    "category": "quality",
                    "priority": "high",
                    "priority_score": 78,
                    "collaboration_tier": "human_ai",
                    "reason": f"官方服务体验分总分 {serv_score if serv_score is not None else '—'}（满分5），{low_dim}仅 {low_val}，拖累店铺服务权重。",
                    "action": "针对低分维度复盘差评与慢响应会话，制定专项改进。",
                    "draft": "按低分维度拆解改进清单并跟进。",
                    "create_action": True,
                    "evidence": [{"shop_id": sid, "cstmr_serv_score": serv_score, "jcfw_lm_score": jcfw}],
                })
            items = ms.get("improvement_items") or []
            if items:
                top = items[:3]
                names = "、".join(str(x.get("name") or "") for x in top if x.get("name"))
                findings.append({
                    "code": f"empowerment_improvements:{sid}",
                    "shop_id": sid,
                    "title": "平台建议优先提升短板项",
                    "category": "quality",
                    "priority": "medium",
                    "priority_score": 50,
                    "collaboration_tier": "human_ai",
                    "reason": f"数据赋能运营给出的短板项：{names}（官方店铺评分口径）。",
                    "action": "按平台建议逐项改进，可显著提升店铺评分与流量权重。",
                    "draft": None,
                    "create_action": False,
                    "evidence": [{"shop_id": sid, "items": top}],
                })

        critical_alerts = [a for a in alerts if str(a.get("severity") or "").lower() in {"critical", "error", "high"}]
        if critical_alerts:
            findings.append({
                "code": "critical_alerts",
                "title": f"{len(critical_alerts)} 条高优先级告警未处理",
                "category": "alerts",
                "priority": "urgent",
                "priority_score": 95,
                "collaboration_tier": "human_ai",
                "reason": "存在连接/Cookie/LLM 等关键告警。",
                "action": "先处理告警中心，再恢复自动回复与同步。",
                "draft": "逐条处理关键告警并验证恢复。",
                "create_action": True,
                "evidence": [{"id": a.get("id"), "title": a.get("title")} for a in critical_alerts[:8]],
            })
        elif alerts:
            findings.append({
                "code": "open_alerts",
                "title": f"{len(alerts)} 条告警待处理",
                "category": "alerts",
                "priority": "medium",
                "priority_score": 45,
                "collaboration_tier": "semi_auto",
                "reason": "存在未解决运营告警。",
                "action": "在告警中心确认并关闭已恢复项。",
                "draft": "清理无效告警，保留真实风险。",
                "create_action": False,
                "evidence": [{"count": len(alerts)}],
            })

        if not findings:
            findings.append({
                "code": "healthy",
                "title": "暂无明显异常",
                "category": "operations",
                "priority": "low",
                "priority_score": 5,
                "collaboration_tier": "auto",
                "reason": "会话、售后与质量信号未触发阈值。",
                "action": "维持巡检与日报；继续沉淀高频问题为 Skill。",
                "draft": None,
                "create_action": False,
                "evidence": [{"summary": summary}],
            })
        return findings


    def _should_enhance(self, enhance: Optional[bool]) -> bool:
        """Hermes enhancement is optional and never required for production safety."""
        if enhance is False:
            return False
        if enhance is True:
            return True
        try:
            from config import get_config
            return bool(get_config("agent.ops_enhance", False))
        except Exception:
            return False

    def _hermes_client(self):
        from config import get_config
        from Agent.CustomerAgent.custom.hermes_learning import HermesCapabilityClient, HermesProposalError

        endpoint = str(get_config("agent.hermes_endpoint", "http://127.0.0.1:8642/v1") or "").strip()
        model = str(get_config("agent.hermes_model", "hermes-agent") or "").strip()
        api_key = str(get_config("agent.hermes_api_key", "") or "").strip()
        if not endpoint or not model:
            raise HermesProposalError("Hermes 未配置")
        return HermesCapabilityClient(endpoint=endpoint, model=model, api_key=api_key)

    def _merge_finding(self, base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
        merged = dict(base)
        for key in ("title", "reason", "action", "draft", "category"):
            value = override.get(key)
            if value not in (None, ""):
                merged[key] = str(value)[:2000] if key != "title" else str(value)[:255]
        if override.get("priority") in self.PRIORITIES:
            merged["priority"] = override["priority"]
            merged["priority_score"] = self._score_for_priority(override["priority"])
        tier = str(override.get("collaboration_tier") or "").strip()
        if tier in self.TIERS:
            # Never silently promote high-risk findings to auto.
            if base.get("collaboration_tier") == "human_ai" and tier == "auto":
                tier = "human_ai"
            merged["collaboration_tier"] = tier
        return merged

    def _hermes_enhance_diagnosis(
        self,
        *,
        shop_id: str,
        findings: List[Dict[str, Any]],
        metrics_snapshot: Dict[str, Any],
        summary_text: str,
    ) -> Optional[Dict[str, Any]]:
        agent_context = self._shared_agent_context(
            shop_id=shop_id,
            query=" ".join(
                str(f.get("title") or f.get("code") or "")
                for f in (findings or [])[:12]
            ),
        )
        try:
            client = self._hermes_client()
            payload = client.enhance_diagnosis_findings(
                shop_id=shop_id,
                findings=findings,
                metrics_snapshot={
                    "days": metrics_snapshot.get("days"),
                    "summary": metrics_snapshot.get("summary"),
                    "commerce": metrics_snapshot.get("commerce"),
                    "alerts": metrics_snapshot.get("alerts"),
                    "workbench_open": metrics_snapshot.get("workbench_open"),
                },
                agent_context=agent_context,
            )
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        raw_findings = payload.get("findings")
        merged_findings = findings
        if isinstance(raw_findings, list) and raw_findings:
            by_code = {str(f.get("code") or ""): f for f in findings}
            rebuilt: List[Dict[str, Any]] = []
            seen = set()
            for item in raw_findings:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("code") or "")
                base = by_code.get(code)
                if base is None:
                    # Only allow refining known rule findings; ignore invented codes.
                    continue
                rebuilt.append(self._merge_finding(base, item))
                seen.add(code)
            for finding in findings:
                if str(finding.get("code") or "") not in seen:
                    rebuilt.append(finding)
            if rebuilt:
                rebuilt.sort(key=lambda x: (-int(x.get("priority_score") or 0), x.get("code") or ""))
                merged_findings = rebuilt
        summary = str(payload.get("summary") or "").strip() or summary_text
        return {
            "summary": summary[:2000],
            "findings": merged_findings,
            "notes": "hermes hybrid enhance applied",
            "agent_persona": agent_context.get("persona_summary"),
        }

    def _hermes_enhance_work_item(
        self,
        item: Dict[str, Any],
        base: Dict[str, Any],
        *,
        agent_context: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        try:
            client = self._hermes_client()
            payload = client.enhance_work_item_suggestion(
                item=item,
                base_suggestion=base,
                agent_context=agent_context or {},
            )
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        result = dict(base)
        for key in ("category", "risk_level", "next_action", "draft_text", "internal_note"):
            value = payload.get(key)
            if value not in (None, ""):
                limit = 12000 if key in {"draft_text", "internal_note"} else 500
                result[key] = str(value)[:limit]
        tier = str(payload.get("collaboration_tier") or "").strip()
        if tier in self.TIERS:
            if base.get("collaboration_tier") == "human_ai" and tier == "auto":
                tier = "human_ai"
            result["collaboration_tier"] = tier
            result["collaboration_tier_label"] = self._tier_label(tier)
            result["requires_human_confirmation"] = tier != "auto"
        focus = payload.get("evidence_focus")
        if isinstance(focus, list):
            result["evidence_focus"] = [str(x)[:200] for x in focus if str(x).strip()][:20]
        # Hard product law: never auto-execute platform mutations.
        result["auto_executable"] = False
        result["generated_by"] = "hybrid"
        result["generated_at"] = datetime.now().isoformat()
        if isinstance(base.get("shared_persona"), dict):
            result["shared_persona"] = base.get("shared_persona")
        elif agent_context:
            result["shared_persona"] = {
                "applied": True,
                "persona_summary": agent_context.get("persona_summary"),
                "source": "hermes_context",
            }
        return result

    def confirm_work_item_handoff(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        preview_key: str,
        actor: str = "local-operator",
        mark_action_done: bool = True,
    ) -> Dict[str, Any]:
        """Semi-auto confirm: operator accepts draft and opens official handoff path.

        Never submits refunds/appeals/tickets to PDD. Only updates internal workflow
        to awaiting_official and records audit-friendly action state.
        """
        result = commerce_service.confirm_official_handoff(
            shop_id,
            resource_type,
            external_id,
            preview_key=preview_key,
            actor=actor,
        )
        source_id = f"{shop_id}:{resource_type}:{external_id}"
        if mark_action_done:
            open_items = self.list_action_items(
                shop_id=shop_id,
                status="open",
                limit=200,
            )
            for action in open_items:
                if action.get("source_type") == "workbench" and action.get("source_id") == source_id:
                    self.update_action_item(
                        action["id"],
                        {
                            "status": "done",
                            "suggested_action": "已确认内部草稿并交接官方后台（未自动提交平台）",
                        },
                        actor=actor,
                    )
        result["platform_mutated"] = False
        result["collaboration_note"] = "半自动确认完成：仅内部状态推进，平台写操作仍由人工在官方页执行"
        try:
            progressed = self.sync_work_item_execution_progress(
                shop_id=shop_id,
                resource_type=resource_type,
                external_id=external_id,
                event="handoff_confirmed",
                actor=actor,
                item=result.get("item"),
            )
            if progressed:
                result["item"] = progressed.get("item") or result.get("item")
                if progressed.get("execution_plan"):
                    result["execution_plan"] = progressed.get("execution_plan")
        except Exception as exc:
            logger.debug("execution progress after handoff skipped: %s", exc)
        return result

    def sync_work_item_execution_progress(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        event: str,
        actor: str = "local-operator",
        item: Optional[Dict[str, Any]] = None,
        step_id: Optional[str] = None,
        note: Optional[str] = None,
        learning: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Advance nested execution_plan step statuses after internal workbench events.

        Internal-only runtime. Never mutates PDD and never auto-publishes learning.
        """
        event_name = str(event or "").strip()
        if event_name not in self.EXEC_RUNTIME_EVENTS:
            raise ValueError("无效的执行计划推进事件")
        current = item or commerce_service.get_work_item(shop_id, resource_type, external_id)
        if current is None:
            return None
        suggestion = current.get("ai_suggestion") if isinstance(current.get("ai_suggestion"), dict) else {}
        plan = None
        if isinstance(current.get("execution_plan"), dict):
            plan = dict(current.get("execution_plan") or {})
        elif isinstance(suggestion.get("execution_plan"), dict):
            plan = dict(suggestion.get("execution_plan") or {})
        if not plan:
            # Soft create a rules plan so result/confirm can still track progress.
            try:
                plan = self.plan_work_item_execution(current, enhance=False)
            except Exception as exc:
                logger.debug("auto plan for progress failed: %s", exc)
                return None
        plan = self._normalize_execution_plan(plan, fallback_suggestion=suggestion or None)
        plan = self._decorate_execution_plan_runtime(
            plan,
            item=current,
            event=event_name,
            actor=actor,
            step_id=step_id,
            note=note,
            learning=learning,
        )
        nested = self._execution_plan_persist_payload(plan, suggestion)
        next_suggestion = {
            **suggestion,
            "execution_plan": nested,
        }
        if plan.get("collaboration_tier") and not next_suggestion.get("collaboration_tier"):
            next_suggestion["collaboration_tier"] = plan.get("collaboration_tier")
        saved = commerce_service.save_work_item(
            shop_id,
            resource_type,
            external_id,
            {
                "workflow_status": current.get("workflow_status") or "new",
                "priority_override": current.get("priority_override"),
                "assignee": current.get("assignee"),
                "next_action": current.get("next_action") or plan.get("next_operator_action"),
                "draft_text": current.get("draft_text"),
                "internal_note": current.get("internal_note"),
                "evidence_checklist": current.get("evidence_checklist") or [],
                "collaboration_tier": current.get("collaboration_tier")
                or plan.get("collaboration_tier")
                or suggestion.get("collaboration_tier"),
                "ai_suggestion": next_suggestion,
            },
            actor=actor,
        )
        # save_work_item clears preview markers; re-attach if present for confirm continuity.
        preview_key = current.get("preview_key")
        previewed_at = current.get("previewed_at")
        if preview_key or previewed_at:
            try:
                from database.models import CommerceWorkItem
                from database.db_manager import db_manager
                with db_manager.session_scope() as session:
                    row = session.query(CommerceWorkItem).filter(
                        CommerceWorkItem.shop_raw_id == str(shop_id),
                        CommerceWorkItem.resource_type == resource_type,
                        CommerceWorkItem.external_id == str(external_id),
                    ).first()
                    if row is not None:
                        if preview_key:
                            row.preview_key = str(preview_key)[:128]
                        # previewed_at may already be datetime/iso; leave existing if unset
                        session.flush()
                        source = commerce_service._load_source(shop_id, resource_type, external_id)
                        if source is not None:
                            saved = commerce_service._work_item_dict(source, row)
            except Exception as exc:
                logger.debug("preview marker restore skipped: %s", exc)
        # Surface last learning/result progress for UI reload (ids only, no draft body).
        if event_name in {"learning_captured", "result_recorded", "handoff_confirmed"} and isinstance(learning, dict) and learning:
            learning_surface = self._learning_surface_payload(learning)
            if learning_surface is not None:
                plan = dict(plan)
                plan["last_execution"] = self._last_execution_persist_payload(
                    {
                        "step_id": "learn" if event_name == "learning_captured" else (
                            "record_result" if event_name == "result_recorded" else "handoff"
                        ),
                        "step_kind": "learn" if event_name == "learning_captured" else (
                            "record_result" if event_name == "result_recorded" else "handoff"
                        ),
                        "step_title": (
                            "沉淀学习提案（可选）"
                            if event_name == "learning_captured"
                            else (
                                "回填官方处理结果"
                                if event_name == "result_recorded"
                                else "官方后台人工提交"
                            )
                        ),
                        "owner": "agent" if event_name == "learning_captured" else "human",
                        "outcome_note": (
                            note
                            or (
                                "已生成待审学习提案/记忆候选（proposal-only，永不 auto_publish）"
                                if event_name == "learning_captured"
                                else (
                                    "官方结果已回填（仅系统内状态，永不提交平台）"
                                    if event_name == "result_recorded"
                                    else "半自动确认交接完成（永不提交平台）"
                                )
                            )
                        ),
                        "draft_updated": False,
                        "hermes_assisted": False,
                        "event": event_name,
                        "executed_at": datetime.now().isoformat(),
                        "executed": True,
                        "learning": learning_surface,
                    },
                    learning=learning,
                )
                saved = dict(saved)
                saved["execution_plan"] = plan
        elif event_name in {"result_recorded", "handoff_confirmed"}:
            # Even without learning, keep a lightweight progress surface.
            plan = dict(plan)
            plan["last_execution"] = self._last_execution_persist_payload(
                {
                    "step_id": "record_result" if event_name == "result_recorded" else "handoff",
                    "step_kind": "record_result" if event_name == "result_recorded" else "handoff",
                    "step_title": (
                        "回填官方处理结果"
                        if event_name == "result_recorded"
                        else "官方后台人工提交"
                    ),
                    "owner": "human",
                    "outcome_note": note
                    or (
                        "官方结果已回填（仅系统内状态，永不提交平台）"
                        if event_name == "result_recorded"
                        else "半自动确认交接完成（永不提交平台）"
                    ),
                    "draft_updated": False,
                    "hermes_assisted": False,
                    "event": event_name,
                    "executed_at": datetime.now().isoformat(),
                    "executed": True,
                }
            )
            saved = dict(saved)
            saved["execution_plan"] = plan

        saved["execution_plan"] = plan
        return {
            "item": saved,
            "execution_plan": plan,
            "event": event_name,
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
        }


    def _learning_surface_payload(self, learning: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Lightweight proposal-only learning surface for last_execution (no draft body)."""
        if not isinstance(learning, dict) or not learning:
            return None
        payload: Dict[str, Any] = {
            "feedback_id": learning.get("feedback_id"),
            "proposal_id": learning.get("proposal_id"),
            "proposal_status": learning.get("proposal_status")
            or ("pending_review" if learning.get("proposal_id") else None),
            "memory_id": learning.get("memory_id"),
            "proposal_only": True,
            "auto_publish": False,
        }
        if not any(payload.get(k) for k in ("feedback_id", "proposal_id", "memory_id")):
            if learning.get("error"):
                payload["error"] = str(learning.get("error"))[:120]
                return payload
            return None
        return payload

    def _last_execution_persist_payload(
        self,
        last_execution: Dict[str, Any],
        *,
        learning: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Persistable last_execution: readiness/learning ids only, never draft body."""
        learning_dict = learning if isinstance(learning, dict) else (
            last_execution.get("learning") if isinstance(last_execution.get("learning"), dict) else {}
        )
        learning_surface = self._learning_surface_payload(learning_dict)
        verify_payload = (
            last_execution.get("verify")
            if isinstance(last_execution.get("verify"), dict)
            else None
        )
        readiness = None
        if isinstance(verify_payload, dict):
            readiness = str(verify_payload.get("readiness") or "").strip() or None
        if readiness is None:
            readiness = str(last_execution.get("readiness") or "").strip() or None
        out: Dict[str, Any] = {
            "step_id": last_execution.get("step_id"),
            "step_kind": last_execution.get("step_kind"),
            "step_title": last_execution.get("step_title"),
            "owner": last_execution.get("owner"),
            "outcome_note": (last_execution.get("outcome_note") or "")[:500] or None,
            "draft_updated": bool(last_execution.get("draft_updated")),
            "hermes_assisted": bool(last_execution.get("hermes_assisted")),
            "event": last_execution.get("event"),
            "executed_at": last_execution.get("executed_at"),
            "executed": bool(last_execution.get("executed", True)),
            "readiness": readiness,
            "learning_proposal_id": (learning_dict or {}).get("proposal_id")
            or (learning_surface or {}).get("proposal_id"),
            "learning_feedback_id": (learning_dict or {}).get("feedback_id")
            or (learning_surface or {}).get("feedback_id"),
            "learning_memory_id": (learning_dict or {}).get("memory_id")
            or (learning_surface or {}).get("memory_id"),
            "platform_mutated": False,
            "can_submit": False,
        }
        if learning_surface is not None:
            out["learning"] = learning_surface
        if isinstance(verify_payload, dict):
            out["verify"] = {
                "readiness": readiness,
                "evidence_total": verify_payload.get("evidence_total"),
                "evidence_checked": verify_payload.get("evidence_checked"),
                "missing_evidence": list(verify_payload.get("missing_evidence") or [])[:8],
                "has_draft": bool(verify_payload.get("has_draft")),
                "hermes_assisted": bool(
                    verify_payload.get("hermes_assisted") or last_execution.get("hermes_assisted")
                ),
            }
        return out

    def advance_work_item_execution(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        actor: str = "local-operator",
        step_id: Optional[str] = None,
        note: Optional[str] = None,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Operator-driven internal step advance with real agent-owned execution.

        Runs internal verify/draft/learn work when possible, then advances step status.
        Human platform handoff/result steps cannot be force-completed here.
        Never mutates PDD and never auto-publishes learning.
        """
        item = commerce_service.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        plan = None
        if isinstance(item.get("execution_plan"), dict):
            plan = item.get("execution_plan")
        elif isinstance(suggestion.get("execution_plan"), dict):
            plan = suggestion.get("execution_plan")
        if not isinstance(plan, dict) or not (plan.get("steps") or []):
            raise ValueError("请先生成受控执行计划")
        steps = [s for s in (plan.get("steps") or []) if isinstance(s, dict)]
        target = None
        if step_id:
            target = next((s for s in steps if str(s.get("id")) == str(step_id)), None)
            if target is None:
                raise ValueError("执行步骤不存在")
        else:
            target = next((s for s in steps if s.get("status") == "active"), None)
            if target is None:
                target = next((s for s in steps if s.get("status") in {None, "", "pending"}), None)
        if target is None:
            raise ValueError("没有可推进的执行步骤")
        kind = str(target.get("kind") or "")
        owner = str(target.get("owner") or "human")
        # Hard law: never complete platform handoff/result via this internal API.
        if kind in {"handoff", "record_result"} or str(target.get("tool") or "") in {
            "official_handoff",
            "result_backfill",
        }:
            raise ValueError("官方交接/结果回填步骤须走半自动确认或结果回填，不能在此直接完成")
        if owner == "human" and kind in {"review", "handoff", "record_result"}:
            raise ValueError("该人工步骤须走预览确认或结果回填完成")

        execution = self._execute_agent_owned_step(
            item=item,
            step=target,
            actor=actor,
            note=note,
            enhance=enhance,
        )
        current_item = execution.get("item") if isinstance(execution.get("item"), dict) else item
        learning = execution.get("learning") if isinstance(execution.get("learning"), dict) else {}
        outcome_note = str(execution.get("outcome_note") or note or "").strip() or None

        event = "manual_advance"
        if learning and (learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id")):
            event = "learning_captured"
        elif execution.get("draft_updated"):
            event = "draft_ready"

        progressed = self.sync_work_item_execution_progress(
            shop_id=shop_id,
            resource_type=resource_type,
            external_id=external_id,
            event=event,
            actor=actor,
            item=current_item,
            step_id=str(target.get("id")),
            note=outcome_note,
            learning=learning or None,
        )
        if not progressed:
            raise ValueError("执行计划推进失败")

        plan_out = progressed.get("execution_plan") if isinstance(progressed.get("execution_plan"), dict) else {}
        verify_payload = execution.get("verify") if isinstance(execution.get("verify"), dict) else None
        learning_surface = self._learning_surface_payload(learning if isinstance(learning, dict) else None)
        readiness = None
        if isinstance(verify_payload, dict):
            readiness = str(verify_payload.get("readiness") or "").strip() or None
        last_execution = {
            "step_id": str(target.get("id")),
            "step_kind": kind,
            "step_title": target.get("title"),
            "owner": owner,
            "executed": bool(execution.get("executed")),
            "outcome_note": outcome_note,
            "draft_updated": bool(execution.get("draft_updated")),
            "learning": learning_surface,
            "learning_proposal_id": (learning or {}).get("proposal_id") if learning else None,
            "learning_feedback_id": (learning or {}).get("feedback_id") if learning else None,
            "learning_memory_id": (learning or {}).get("memory_id") if learning else None,
            "verify": verify_payload,
            "readiness": readiness,
            "hermes_assisted": bool(execution.get("hermes_assisted")),
            "event": event,
            "executed_at": datetime.now().isoformat(),
            "platform_mutated": False,
            "can_submit": False,
        }
        if isinstance(plan_out, dict):
            plan_out = dict(plan_out)
            plan_out["last_execution"] = last_execution
            # Persist lightweight last_execution on nested plan for reload.
            try:
                item_after = progressed.get("item") if isinstance(progressed.get("item"), dict) else current_item
                suggestion_after = (
                    item_after.get("ai_suggestion")
                    if isinstance((item_after or {}).get("ai_suggestion"), dict)
                    else {}
                )
                nested = self._execution_plan_persist_payload(plan_out, suggestion_after)
                verify_payload = (
                    last_execution.get("verify")
                    if isinstance(last_execution.get("verify"), dict)
                    else None
                )
                readiness = None
                if isinstance(verify_payload, dict):
                    readiness = str(verify_payload.get("readiness") or "").strip() or None
                nested["last_execution"] = self._last_execution_persist_payload(
                    last_execution,
                    learning=learning if isinstance(learning, dict) else None,
                )
                next_suggestion = {
                    **suggestion_after,
                    "execution_plan": nested,
                }
                saved = commerce_service.save_work_item(
                    shop_id,
                    resource_type,
                    external_id,
                    {
                        "workflow_status": (item_after or {}).get("workflow_status") or "new",
                        "priority_override": (item_after or {}).get("priority_override"),
                        "assignee": (item_after or {}).get("assignee"),
                        "next_action": (item_after or {}).get("next_action") or plan_out.get("next_operator_action"),
                        "draft_text": (item_after or {}).get("draft_text"),
                        "internal_note": (item_after or {}).get("internal_note"),
                        "evidence_checklist": (item_after or {}).get("evidence_checklist") or [],
                        "collaboration_tier": (item_after or {}).get("collaboration_tier")
                        or plan_out.get("collaboration_tier")
                        or suggestion_after.get("collaboration_tier"),
                        "ai_suggestion": next_suggestion,
                    },
                    actor=actor,
                )
                saved["execution_plan"] = plan_out
                progressed = {
                    **progressed,
                    "item": saved,
                    "execution_plan": plan_out,
                }
            except Exception as exc:
                logger.debug("persist last_execution skipped: %s", exc)
                progressed = {**progressed, "execution_plan": plan_out}

        return {
            **progressed,
            "event": event,
            "step_execution": last_execution,
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
        }

    def capture_work_item_learning(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        actor: str = "local-operator",
        note: Optional[str] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Explicit proposal-only learning capture after result / handoff (or anytime).

        One-click SOP沉淀 when auto result-learning was empty or learn step skipped.
        Never platform-submits; never auto_publish. Reuses existing learning surface
        unless force=True.
        """
        item = commerce_service.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")

        suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        plan = None
        if isinstance(item.get("execution_plan"), dict):
            plan = item.get("execution_plan")
        elif isinstance(suggestion.get("execution_plan"), dict):
            plan = suggestion.get("execution_plan")

        existing_surface = None
        if isinstance(plan, dict):
            last = plan.get("last_execution") if isinstance(plan.get("last_execution"), dict) else {}
            existing_surface = self._learning_surface_payload(
                last.get("learning") if isinstance(last.get("learning"), dict) else {
                    "proposal_id": last.get("learning_proposal_id"),
                    "feedback_id": last.get("learning_feedback_id"),
                    "memory_id": last.get("learning_memory_id"),
                }
            )

        if existing_surface is not None and not force:
            out_plan = dict(plan) if isinstance(plan, dict) else {}
            if out_plan and not isinstance(out_plan.get("last_execution"), dict):
                out_plan["last_execution"] = self._last_execution_persist_payload(
                    {
                        "step_id": "learn",
                        "step_kind": "learn",
                        "step_title": "沉淀学习提案（可选）",
                        "owner": "agent",
                        "executed": True,
                        "event": "learning_captured",
                        "learning": existing_surface,
                    },
                    learning=existing_surface,
                )
            return {
                "item": item,
                "execution_plan": out_plan or plan,
                "learning": existing_surface,
                "already_captured": True,
                "captured": False,
                "event": "learning_already_present",
                "outcome_note": "已有学习沉淀表面（proposal-only），未重复创建",
                "platform_mutated": False,
                "auto_executable": False,
                "can_submit": False,
                "auto_publish": False,
                "proposal_only": True,
            }

        if not self._learning_enabled():
            raise ValueError("学习观察未启用：请在 Agent 配置中开启 learning.enabled（仍为 proposal-only）")

        draft = str(item.get("draft_text") or "").strip()
        result_note = str(item.get("result_note") or "").strip()
        note_text = str(note or "").strip()
        if not draft and not result_note and not note_text:
            raise ValueError("无可沉淀内容：请先填写处理草稿、官方结果备注或操作备注")

        # Prefer result-oriented source when official result exists.
        source_kind = "workbench_explicit_learn"
        if result_note or str(item.get("workflow_status") or "") in {
            "official_submitted",
            "closed",
            "ignored",
        }:
            source_kind = "workbench_post_result_learn"

        capture_note = note_text or result_note or None
        learning = self._capture_workbench_learning(
            item=item,
            actor=actor,
            source_kind=source_kind,
            note=capture_note,
        )
        if not learning:
            raise ValueError("学习沉淀失败：未生成反馈/提案（请检查学习配置与内容）")

        progressed = self.sync_work_item_execution_progress(
            shop_id=shop_id,
            resource_type=resource_type,
            external_id=external_id,
            event="learning_captured",
            actor=actor,
            item=item,
            learning=learning,
            note=capture_note or "操作员一键沉淀学习提案（proposal-only）",
        )
        plan_out = (
            progressed.get("execution_plan")
            if isinstance(progressed, dict) and isinstance(progressed.get("execution_plan"), dict)
            else (plan if isinstance(plan, dict) else {})
        )
        item_out = (
            progressed.get("item")
            if isinstance(progressed, dict) and isinstance(progressed.get("item"), dict)
            else item
        )
        surface = self._learning_surface_payload(learning) or {
            "proposal_id": learning.get("proposal_id"),
            "feedback_id": learning.get("feedback_id"),
            "memory_id": learning.get("memory_id"),
            "proposal_status": learning.get("proposal_status"),
            "proposal_only": True,
            "auto_publish": False,
        }
        last_execution = self._last_execution_persist_payload(
            {
                "step_id": "learn",
                "step_kind": "learn",
                "step_title": "沉淀学习提案（可选）",
                "owner": "agent",
                "executed": True,
                "event": "learning_captured",
                "executed_at": datetime.now().isoformat(),
                "outcome_note": (
                    "已一键生成待审学习提案"
                    + (f"（proposal #{learning.get('proposal_id')}）" if learning.get("proposal_id") else "")
                    + "，未自动发布"
                )[:500],
                "learning": surface,
                "hermes_assisted": False,
                "draft_updated": False,
            },
            learning=learning,
        )
        if isinstance(plan_out, dict):
            plan_out = dict(plan_out)
            plan_out["last_execution"] = last_execution
            # Persist nested plan so reload keeps learning surface (ids only).
            try:
                suggestion_after = (
                    item_out.get("ai_suggestion")
                    if isinstance((item_out or {}).get("ai_suggestion"), dict)
                    else {}
                )
                nested = self._execution_plan_persist_payload(plan_out, suggestion_after)
                nested["last_execution"] = last_execution
                next_suggestion = {
                    **suggestion_after,
                    "execution_plan": nested,
                }
                saved = commerce_service.save_work_item(
                    shop_id,
                    resource_type,
                    external_id,
                    {
                        "workflow_status": (item_out or {}).get("workflow_status") or "new",
                        "priority_override": (item_out or {}).get("priority_override"),
                        "assignee": (item_out or {}).get("assignee"),
                        "next_action": (item_out or {}).get("next_action")
                        or plan_out.get("next_operator_action"),
                        "draft_text": (item_out or {}).get("draft_text"),
                        "internal_note": (item_out or {}).get("internal_note"),
                        "evidence_checklist": (item_out or {}).get("evidence_checklist") or [],
                        "collaboration_tier": (item_out or {}).get("collaboration_tier")
                        or plan_out.get("collaboration_tier")
                        or suggestion_after.get("collaboration_tier"),
                        "ai_suggestion": next_suggestion,
                    },
                    actor=actor,
                )
                saved = dict(saved)
                saved["execution_plan"] = plan_out
                item_out = saved
            except Exception as exc:
                logger.debug("persist capture last_execution skipped: %s", exc)
                if isinstance(item_out, dict):
                    item_out = dict(item_out)
                    item_out["execution_plan"] = plan_out
        elif isinstance(item_out, dict):
            item_out = dict(item_out)
            if isinstance(plan_out, dict):
                item_out["execution_plan"] = plan_out

        return {
            "item": item_out,
            "execution_plan": plan_out,
            "learning": surface,
            "already_captured": False,
            "captured": True,
            "event": "learning_captured",
            "outcome_note": (
                "已一键生成待审学习提案"
                + (f"（proposal #{learning.get('proposal_id')}）" if learning.get("proposal_id") else "")
                + "，proposal-only，永不 auto_publish"
            )[:500],
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
            "auto_publish": False,
            "proposal_only": True,
            "source_kind": source_kind,
        }

    def run_work_item_execution_until_human(
        self,
        *,
        shop_id: str,
        resource_type: str,
        external_id: str,
        actor: str = "local-operator",
        note: Optional[str] = None,
        ensure_plan: bool = True,
        max_steps: int = 5,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Run consecutive agent-owned internal steps until a human gate.

        Stops before review / official handoff / result backfill. Never mutates
        PDD and never auto-publishes learning.
        """
        max_n = max(1, min(int(max_steps or 5), 8))
        item = commerce_service.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")

        suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        plan = None
        if isinstance(item.get("execution_plan"), dict):
            plan = item.get("execution_plan")
        elif isinstance(suggestion.get("execution_plan"), dict):
            plan = suggestion.get("execution_plan")

        plan_created = False
        if (not isinstance(plan, dict) or not (plan.get("steps") or [])) and ensure_plan:
            # Do not seed draft so verify/draft agent steps still do real work.
            applied = self.apply_work_item_execution_plan(
                shop_id=shop_id,
                resource_type=resource_type,
                external_id=external_id,
                actor=actor,
                accept_draft=False,
                enhance=enhance,
                seed_draft=False,
            )
            item = applied.get("item") or commerce_service.get_work_item(shop_id, resource_type, external_id)
            plan = applied.get("execution_plan") or ((item or {}).get("execution_plan"))
            plan_created = True
        if not isinstance(plan, dict) or not (plan.get("steps") or []):
            raise ValueError("请先生成受控执行计划")

        steps_executed: List[Dict[str, Any]] = []
        last = {
            "item": item,
            "execution_plan": plan,
            "event": "plan_created" if plan_created else None,
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
        }
        stop_reason = "completed_agent_steps"
        stop_step: Optional[Dict[str, Any]] = None

        for _ in range(max_n):
            current = commerce_service.get_work_item(shop_id, resource_type, external_id) or last.get("item")
            if current is None:
                stop_reason = "item_missing"
                break
            suggestion = current.get("ai_suggestion") if isinstance(current.get("ai_suggestion"), dict) else {}
            plan = None
            if isinstance(current.get("execution_plan"), dict):
                plan = current.get("execution_plan")
            elif isinstance(suggestion.get("execution_plan"), dict):
                plan = suggestion.get("execution_plan")
            if not isinstance(plan, dict):
                stop_reason = "plan_missing"
                break
            steps = [s for s in (plan.get("steps") or []) if isinstance(s, dict)]
            target = next((s for s in steps if s.get("status") == "active"), None)
            if target is None:
                target = next((s for s in steps if s.get("status") in {None, "", "pending"}), None)
            if target is None:
                stop_reason = "no_pending_steps"
                break

            kind = str(target.get("kind") or "")
            owner = str(target.get("owner") or "human")
            tool = str(target.get("tool") or "")
            is_platform_gate = kind in {"handoff", "record_result"} or tool in {
                "official_handoff",
                "result_backfill",
            }
            is_human_gate = owner == "human" or kind == "review" or is_platform_gate
            if is_human_gate:
                stop_reason = "waiting_human"
                stop_step = {
                    "step_id": target.get("id"),
                    "step_kind": kind,
                    "step_title": target.get("title"),
                    "owner": owner,
                    "tool": tool,
                }
                last = {
                    "item": current,
                    "execution_plan": plan,
                    "event": (last or {}).get("event"),
                    "platform_mutated": False,
                    "auto_executable": False,
                    "can_submit": False,
                }
                break

            # Agent-owned only from here.
            try:
                advanced = self.advance_work_item_execution(
                    shop_id=shop_id,
                    resource_type=resource_type,
                    external_id=external_id,
                    actor=actor,
                    step_id=str(target.get("id")),
                    note=note if not steps_executed else None,
                    enhance=enhance,
                )
            except ValueError as exc:
                stop_reason = "blocked"
                stop_step = {
                    "step_id": target.get("id"),
                    "step_kind": kind,
                    "step_title": target.get("title"),
                    "owner": owner,
                    "error": str(exc)[:300],
                }
                break

            step_exec = advanced.get("step_execution") if isinstance(advanced.get("step_execution"), dict) else {}
            steps_executed.append(
                {
                    "step_id": step_exec.get("step_id") or target.get("id"),
                    "step_kind": step_exec.get("step_kind") or kind,
                    "step_title": step_exec.get("step_title") or target.get("title"),
                    "event": advanced.get("event") or step_exec.get("event"),
                    "outcome_note": step_exec.get("outcome_note"),
                    "draft_updated": bool(step_exec.get("draft_updated")),
                    "learning_proposal_id": ((step_exec.get("learning") or {}) if isinstance(step_exec.get("learning"), dict) else {}).get("proposal_id"),
                    "executed": bool(step_exec.get("executed", True)),
                    "hermes_assisted": bool(step_exec.get("hermes_assisted")),
                }
            )
            last = advanced
            # Continue loop; next iteration reloads plan for the new active step.

        # If we exhausted max steps while still on agent steps, mark capped.
        if len(steps_executed) >= max_n and stop_reason == "completed_agent_steps":
            # Peek whether more agent work remains.
            current = last.get("item") if isinstance(last.get("item"), dict) else None
            plan = last.get("execution_plan") if isinstance(last.get("execution_plan"), dict) else {}
            steps = [s for s in (plan.get("steps") or []) if isinstance(s, dict)]
            nxt = next((s for s in steps if s.get("status") == "active"), None)
            if nxt is not None:
                owner = str(nxt.get("owner") or "human")
                kind = str(nxt.get("kind") or "")
                if owner == "agent" and kind not in {"handoff", "record_result", "review"}:
                    stop_reason = "max_steps_reached"
                    stop_step = {
                        "step_id": nxt.get("id"),
                        "step_kind": kind,
                        "step_title": nxt.get("title"),
                        "owner": owner,
                    }

        plan_out = last.get("execution_plan") if isinstance(last.get("execution_plan"), dict) else plan
        item_out = last.get("item") if isinstance(last.get("item"), dict) else item
        summary_bits = []
        for se in steps_executed:
            label = se.get("step_kind") or se.get("step_id") or "step"
            summary_bits.append(str(label))
        outcome_note = (
            ("已内部执行：" + " → ".join(summary_bits)) if summary_bits else "未执行 Agent 步骤"
        )
        if stop_reason == "waiting_human":
            title = (stop_step or {}).get("step_title") or (stop_step or {}).get("step_kind") or "人工步骤"
            outcome_note = f"{outcome_note}；已停在人工门禁「{title}」"
        elif stop_reason == "max_steps_reached":
            outcome_note = f"{outcome_note}；已达单次内部执行上限"
        elif stop_reason == "blocked":
            outcome_note = f"{outcome_note}；阻塞：{(stop_step or {}).get('error') or '未知'}"

        # Attach pipeline summary on plan for clients (non-authoritative audit).
        if isinstance(plan_out, dict):
            plan_out = dict(plan_out)
            plan_out["last_pipeline"] = {
                "mode": "until_human",
                "steps_executed": steps_executed,
                "stop_reason": stop_reason,
                "stop_step": stop_step,
                "outcome_note": outcome_note[:500],
                "plan_created": plan_created,
                "platform_mutated": False,
                "can_submit": False,
                "executed_at": datetime.now().isoformat(),
            }
            try:
                suggestion_after = (
                    item_out.get("ai_suggestion")
                    if isinstance((item_out or {}).get("ai_suggestion"), dict)
                    else {}
                )
                nested = self._execution_plan_persist_payload(plan_out, suggestion_after)
                nested["last_pipeline"] = {
                    "mode": "until_human",
                    "step_count": len(steps_executed),
                    "step_kinds": [s.get("step_kind") for s in steps_executed],
                    "stop_reason": stop_reason,
                    "stop_step_id": (stop_step or {}).get("step_id"),
                    "outcome_note": outcome_note[:500],
                    "executed_at": datetime.now().isoformat(),
                }
                saved = commerce_service.save_work_item(
                    shop_id,
                    resource_type,
                    external_id,
                    {
                        "workflow_status": (item_out or {}).get("workflow_status") or "new",
                        "priority_override": (item_out or {}).get("priority_override"),
                        "assignee": (item_out or {}).get("assignee"),
                        "next_action": (item_out or {}).get("next_action") or plan_out.get("next_operator_action"),
                        "draft_text": (item_out or {}).get("draft_text"),
                        "internal_note": (item_out or {}).get("internal_note"),
                        "evidence_checklist": (item_out or {}).get("evidence_checklist") or [],
                        "collaboration_tier": (item_out or {}).get("collaboration_tier")
                        or plan_out.get("collaboration_tier")
                        or suggestion_after.get("collaboration_tier"),
                        "ai_suggestion": {**suggestion_after, "execution_plan": nested},
                    },
                    actor=actor,
                )
                saved["execution_plan"] = plan_out
                item_out = saved
            except Exception as exc:
                logger.debug("persist last_pipeline skipped: %s", exc)

        return {
            "item": item_out,
            "execution_plan": plan_out,
            "event": "run_until_human",
            "mode": "until_human",
            "steps_executed": steps_executed,
            "step_count": len(steps_executed),
            "stop_reason": stop_reason,
            "stop_step": stop_step,
            "outcome_note": outcome_note[:500],
            "plan_created": plan_created,
            "platform_mutated": False,
            "auto_executable": False,
            "can_submit": False,
            "step_execution": (steps_executed[-1] if steps_executed else None),
        }

    def _execute_agent_owned_step(
        self,
        *,
        item: Dict[str, Any],
        step: Dict[str, Any],
        actor: str,
        note: Optional[str] = None,
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Run real internal work for agent-owned plan steps (never platform submit)."""
        kind = str(step.get("kind") or "")
        outcome: Dict[str, Any] = {
            "step_id": step.get("id"),
            "step_kind": kind,
            "owner": step.get("owner"),
            "executed": False,
            "draft_updated": False,
            "learning": None,
            "outcome_note": None,
            "item": None,
            "verify": None,
            "platform_mutated": False,
            "can_submit": False,
            "hermes_assisted": False,
        }
        if kind == "verify" or str(step.get("tool") or "") == "internal_check":
            return self._execute_verify_step(
                item=item, step=step, actor=actor, note=note, outcome=outcome, enhance=enhance
            )
        if kind == "draft" or str(step.get("tool") or "") == "draft":
            return self._execute_draft_step(
                item=item, step=step, actor=actor, note=note, outcome=outcome, enhance=enhance
            )
        if kind == "learn" or str(step.get("tool") or "") == "learning_proposal":
            return self._execute_learn_step(
                item=item, step=step, actor=actor, note=note, outcome=outcome, enhance=enhance
            )
        outcome["executed"] = True
        outcome["outcome_note"] = (str(note or "").strip() or f"内部步骤已推进：{step.get('title') or kind}")[:500]
        return outcome

    def _work_item_save_payload(
        self,
        item: Dict[str, Any],
        *,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        overrides = overrides if isinstance(overrides, dict) else {}
        payload = {
            "workflow_status": item.get("workflow_status") or "new",
            "priority_override": item.get("priority_override"),
            "assignee": item.get("assignee"),
            "next_action": item.get("next_action"),
            "draft_text": item.get("draft_text"),
            "internal_note": item.get("internal_note"),
            "evidence_checklist": item.get("evidence_checklist") or [],
            "collaboration_tier": item.get("collaboration_tier"),
            "ai_suggestion": item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {},
        }
        payload.update(overrides)
        return payload

    def _execute_verify_step(
        self,
        *,
        item: Dict[str, Any],
        step: Dict[str, Any],
        actor: str,
        note: Optional[str],
        outcome: Dict[str, Any],
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        evidence = item.get("evidence_checklist") if isinstance(item.get("evidence_checklist"), list) else []
        evidence_rows = [e for e in evidence if isinstance(e, dict)]
        missing = [str(e.get("label") or "未命名证据") for e in evidence_rows if not e.get("checked")]
        checked_n = sum(1 for e in evidence_rows if e.get("checked"))
        total_n = len(evidence_rows)
        has_draft = bool(str(item.get("draft_text") or "").strip())
        notes: List[str] = []
        if total_n:
            if missing:
                notes.append(f"待补举证 {len(missing)}/{total_n}：{'、'.join(missing[:5])}")
            else:
                notes.append(f"举证齐全（{checked_n}/{total_n}）")
        else:
            notes.append("无结构化举证清单，请人工核对订单与售后事实")
        notes.append("已有处理草稿" if has_draft else "尚无处理草稿，下一步可生成草稿")

        agent_context = self._shared_agent_context(
            shop_id=item.get("shop_id") or item.get("shop_raw_id"),
            buyer_uid=item.get("buyer_uid") or item.get("buyer_id"),
            query=" ".join(
                str(x)
                for x in (
                    item.get("title"),
                    item.get("reason"),
                    item.get("resource_type"),
                    item.get("draft_text"),
                    item.get("next_action"),
                )
                if x
            ),
            record_hits=True,
            hit_surface="workbench_verify",
        )
        runtime_hits = agent_context.get("runtime_hits") if isinstance(agent_context, dict) else None
        skill_names = []
        memory_titles = []
        if isinstance(runtime_hits, dict):
            skill_names = [
                str(s.get("name"))
                for s in (runtime_hits.get("skills") or [])
                if isinstance(s, dict) and s.get("name")
            ][:5]
            memory_titles = [
                str(m.get("title"))
                for m in (runtime_hits.get("memories") or [])
                if isinstance(m, dict) and m.get("title")
            ][:5]
            if skill_names:
                notes.append("命中 Skill：" + "、".join(skill_names))
            if memory_titles:
                notes.append("命中记忆：" + "、".join(memory_titles))

        readiness = "ready" if (not missing and (has_draft or total_n == 0)) else ("partial" if not missing else "blocked_evidence")
        if readiness == "ready":
            next_action = "内部核验通过，可生成/核对草稿后预览确认"
        elif readiness == "partial":
            next_action = "事实基本具备，建议生成草稿并补齐人工复核点"
        else:
            next_action = "先补齐举证材料，再生成处理草稿"

        hermes_assisted = False
        if self._should_enhance(enhance):
            try:
                client = self._hermes_client()
                assisted = client.assist_work_item_step(
                    step_kind="verify",
                    item=item,
                    base_result={
                        "readiness": readiness,
                        "outcome_note": "；".join(notes)[:500],
                        "next_action": next_action,
                        "missing_evidence": missing[:10],
                        "evidence_total": total_n,
                        "evidence_checked": checked_n,
                    },
                    agent_context=agent_context if isinstance(agent_context, dict) else {},
                )
                if isinstance(assisted, dict):
                    assisted_readiness = str(assisted.get("readiness") or "").strip()
                    if assisted_readiness in {"ready", "partial", "blocked_evidence"}:
                        # Never upgrade blocked evidence to ready without materials.
                        if missing and assisted_readiness == "ready":
                            assisted_readiness = "partial"
                        readiness = assisted_readiness
                    if assisted.get("next_action"):
                        next_action = str(assisted.get("next_action"))[:500]
                    if assisted.get("outcome_note"):
                        notes.append("Hermes：" + str(assisted.get("outcome_note"))[:240])
                    append = str(assisted.get("internal_note_append") or "").strip()
                    if append:
                        notes.append(append[:240])
                    hermes_assisted = True
            except Exception as exc:
                logger.debug("hermes verify assist skipped: %s", type(exc).__name__)

        if note:
            notes.append(f"操作备注：{str(note).strip()[:200]}")
        verify_line = "；".join(notes)[:500]
        stamp = f"[内部核验 {datetime.now().strftime('%m-%d %H:%M')}] {verify_line}"
        existing_note = str(item.get("internal_note") or "").strip()
        internal_note = stamp if not existing_note else f"{stamp}\n{existing_note}"
        internal_note = internal_note[:12000]

        workflow = str(item.get("workflow_status") or "new")
        if missing and workflow in {"", "new"}:
            workflow = "collecting_evidence"

        suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        if isinstance(runtime_hits, dict) and runtime_hits:
            suggestion = {
                **suggestion,
                "runtime_hits": runtime_hits,
            }

        saved = commerce_service.save_work_item(
            str(item.get("shop_id") or item.get("shop_raw_id") or ""),
            str(item.get("resource_type") or ""),
            str(item.get("external_id") or ""),
            self._work_item_save_payload(
                item,
                overrides={
                    "workflow_status": workflow,
                    "next_action": next_action,
                    "internal_note": internal_note,
                    "ai_suggestion": suggestion,
                    "collaboration_tier": item.get("collaboration_tier") or suggestion.get("collaboration_tier"),
                },
            ),
            actor=actor,
        )
        outcome.update(
            {
                "executed": True,
                "item": saved,
                "outcome_note": verify_line,
                "hermes_assisted": hermes_assisted,
                "verify": {
                    "readiness": readiness,
                    "evidence_total": total_n,
                    "evidence_checked": checked_n,
                    "missing_evidence": missing[:10],
                    "has_draft": has_draft,
                    "skill_names": skill_names,
                    "memory_titles": memory_titles,
                    "hermes_assisted": hermes_assisted,
                },
            }
        )
        return outcome

    def _execute_draft_step(
        self,
        *,
        item: Dict[str, Any],
        step: Dict[str, Any],
        actor: str,
        note: Optional[str],
        outcome: Dict[str, Any],
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        existing_suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        # Rules-first self-contained draft generation; optional Hermes assist fails closed.
        suggestion = self.suggest_work_item(item, enhance=False)
        if existing_suggestion.get("execution_plan"):
            suggestion = {
                **suggestion,
                "execution_plan": existing_suggestion.get("execution_plan"),
            }
        if existing_suggestion.get("shared_persona") and not suggestion.get("shared_persona"):
            suggestion["shared_persona"] = existing_suggestion.get("shared_persona")

        draft = str(suggestion.get("draft_text") or "").strip()
        if not draft:
            draft = str(item.get("draft_text") or "").strip()
        if note and note.strip() and note.strip() not in draft:
            # Operator note becomes an internal cue, not a platform message.
            pass

        workflow = str(item.get("workflow_status") or "new")
        if workflow in {"", "new", "collecting_evidence"}:
            workflow = "draft_ready"

        next_action = suggestion.get("next_action") or item.get("next_action") or "核对草稿后预览确认"
        internal_note = item.get("internal_note")
        if suggestion.get("internal_note") and not str(internal_note or "").strip():
            internal_note = suggestion.get("internal_note")

        hermes_assisted = False
        if self._should_enhance(enhance):
            try:
                agent_context = self._shared_agent_context(
                    shop_id=item.get("shop_id") or item.get("shop_raw_id"),
                    buyer_uid=item.get("buyer_uid") or item.get("buyer_id"),
                    query=" ".join(
                        str(x)
                        for x in (
                            item.get("title"),
                            item.get("reason"),
                            item.get("resource_type"),
                            draft,
                            next_action,
                        )
                        if x
                    ),
                    record_hits=True,
                    hit_surface="workbench_draft",
                )
                client = self._hermes_client()
                assisted = client.assist_work_item_step(
                    step_kind="draft",
                    item=item,
                    base_result={
                        "draft_text": draft[:4000],
                        "next_action": next_action,
                        "internal_note": str(internal_note or "")[:2000],
                        "category": suggestion.get("category"),
                        "risk_level": suggestion.get("risk_level"),
                        "collaboration_tier": suggestion.get("collaboration_tier"),
                    },
                    agent_context=agent_context if isinstance(agent_context, dict) else {},
                )
                if isinstance(assisted, dict):
                    assisted_draft = str(assisted.get("draft_text") or "").strip()
                    if assisted_draft:
                        draft = assisted_draft[:12000]
                        generated = str(suggestion.get("generated_by") or "rules")
                        if "hermes" not in generated:
                            generated = f"{generated}+hermes"
                        suggestion = {
                            **suggestion,
                            "draft_text": draft,
                            "generated_by": generated,
                        }
                    if assisted.get("next_action"):
                        next_action = str(assisted.get("next_action"))[:500]
                        suggestion["next_action"] = next_action
                    if assisted.get("internal_note") and not str(internal_note or "").strip():
                        internal_note = str(assisted.get("internal_note"))[:12000]
                    if isinstance(agent_context.get("runtime_hits"), dict):
                        suggestion = {**suggestion, "runtime_hits": agent_context.get("runtime_hits")}
                    hermes_assisted = True
            except Exception as exc:
                logger.debug("hermes draft assist skipped: %s", type(exc).__name__)

        if note and str(note).strip():
            stamp = f"[草稿推进 {datetime.now().strftime('%m-%d %H:%M')}] {str(note).strip()[:200]}"
            existing = str(internal_note or "").strip()
            internal_note = stamp if not existing else f"{stamp}\n{existing}"

        saved = commerce_service.save_work_item(
            str(item.get("shop_id") or item.get("shop_raw_id") or ""),
            str(item.get("resource_type") or ""),
            str(item.get("external_id") or ""),
            self._work_item_save_payload(
                item,
                overrides={
                    "workflow_status": workflow,
                    "next_action": next_action,
                    "draft_text": draft[:12000] if draft else item.get("draft_text"),
                    "internal_note": str(internal_note or "")[:12000] or None,
                    "ai_suggestion": suggestion,
                    "collaboration_tier": suggestion.get("collaboration_tier") or item.get("collaboration_tier"),
                    "evidence_checklist": item.get("evidence_checklist") or [],
                },
            ),
            actor=actor,
        )

        outcome_note = "已生成/刷新内部处理草稿"
        if draft:
            outcome_note = f"已生成/刷新内部处理草稿（{min(len(draft), 12000)}字）"
        if hermes_assisted:
            outcome_note = f"{outcome_note}；Hermes 已润色草稿"
        if note:
            outcome_note = f"{outcome_note}；备注已记入内部说明"[:500]

        outcome.update(
            {
                "executed": True,
                "draft_updated": bool(draft),
                "item": saved,
                "outcome_note": outcome_note[:500],
                "hermes_assisted": hermes_assisted,
            }
        )
        return outcome

    def _execute_learn_step(
        self,
        *,
        item: Dict[str, Any],
        step: Dict[str, Any],
        actor: str,
        note: Optional[str],
        outcome: Dict[str, Any],
        enhance: Optional[bool] = None,
    ) -> Dict[str, Any]:
        hermes_assist: Optional[Dict[str, Any]] = None
        hermes_assisted = False
        if self._should_enhance(enhance):
            try:
                agent_context = self._shared_agent_context(
                    shop_id=item.get("shop_id") or item.get("shop_raw_id"),
                    buyer_uid=item.get("buyer_uid") or item.get("buyer_id"),
                    query=" ".join(
                        str(x)
                        for x in (
                            item.get("title"),
                            item.get("reason"),
                            item.get("resource_type"),
                            item.get("draft_text"),
                            item.get("result_note"),
                            note,
                        )
                        if x
                    ),
                    record_hits=True,
                    hit_surface="workbench_learn",
                )
                client = self._hermes_client()
                draft = str(item.get("draft_text") or "").strip()
                result_note = str(item.get("result_note") or "").strip()
                assisted = client.assist_work_item_step(
                    step_kind="learn",
                    item=item,
                    base_result={
                        "source_kind": "workbench_advance_learn",
                        "draft_text": draft[:4000],
                        "result_note": result_note[:2000],
                        "operator_note": str(note or "")[:500],
                        "proposal_only": True,
                        "auto_publish": False,
                        "platform_mutated": False,
                    },
                    agent_context=agent_context if isinstance(agent_context, dict) else {},
                )
                if isinstance(assisted, dict) and assisted:
                    hermes_assist = assisted
                    hermes_assisted = True
            except Exception as exc:
                logger.debug("hermes learn assist skipped: %s", type(exc).__name__)

        learning = self._capture_workbench_learning(
            item=item,
            actor=actor,
            source_kind="workbench_advance_learn",
            note=note,
            hermes_assist=hermes_assist,
        )
        if not learning:
            # Soft success: still allow progress with explicit operator note.
            outcome.update(
                {
                    "executed": True,
                    "learning": {},
                    "hermes_assisted": hermes_assisted,
                    "outcome_note": (str(note or "").strip() or "无可沉淀草稿，已跳过学习提案（需有处理草稿）")[:500],
                    "item": item,
                }
            )
            return outcome
        outcome_note = (
            "已生成待审学习提案"
            + (f"（proposal #{learning.get('proposal_id')}）" if learning.get("proposal_id") else "")
            + "，未自动发布"
        )
        if hermes_assisted:
            outcome_note = "Hermes辅助 · " + outcome_note
        if isinstance(hermes_assist, dict) and hermes_assist.get("outcome_note"):
            outcome_note = f"{outcome_note}；{str(hermes_assist.get('outcome_note'))[:200]}"
        outcome.update(
            {
                "executed": True,
                "learning": learning,
                "hermes_assisted": hermes_assisted,
                "outcome_note": outcome_note[:500],
                "item": item,
            }
        )
        return outcome

    @staticmethod
    def _infer_workbench_skill_triggers(
        item: Optional[Dict[str, Any]] = None,
        *,
        note: Optional[str] = None,
        hermes_assist: Optional[Dict[str, Any]] = None,
        limit: int = 12,
    ) -> List[str]:
        """Infer ranking trigger phrases for workbench-learned Skills.

        Product goal: after human approve+publish, similar cases rank this SOP
        higher on the second handling. Never auto-publish; triggers are hints only.
        """
        item = item if isinstance(item, dict) else {}
        assist = hermes_assist if isinstance(hermes_assist, dict) else {}
        candidates: List[str] = []

        def _push(value: Any, *, max_len: int = 40) -> None:
            text = str(value or "").strip()
            if not text:
                return
            # Prefer short operational phrases over long prose.
            for part in re.split(r"[\s,，、/;；|]+", text):
                phrase = part.strip(" 。.!！?？:：()（）[]【】\"'\n\t")
                if 2 <= len(phrase) <= max_len:
                    candidates.append(phrase)
            if 2 <= len(text) <= max_len and text not in candidates:
                candidates.append(text)

        # Hermes-provided triggers first (still proposal-only until publish).
        raw_assist = assist.get("trigger_phrases") or assist.get("triggers") or []
        if isinstance(raw_assist, str):
            raw_assist = [raw_assist]
        if isinstance(raw_assist, list):
            for x in raw_assist:
                _push(x)

        suggestion = item.get("ai_suggestion") if isinstance(item.get("ai_suggestion"), dict) else {}
        for key in ("title", "reason", "resource_type", "next_action"):
            _push(item.get(key))
        _push(suggestion.get("category"))
        _push(suggestion.get("next_action"))
        _push(note)
        # Evidence labels often encode the real handling keywords.
        for row in (item.get("evidence_checklist") or [])[:12]:
            if isinstance(row, dict):
                _push(row.get("label"))
            else:
                _push(row)
        # Resource-type defaults so bare after-sales SOPs still rank.
        resource = str(item.get("resource_type") or "").strip()
        defaults = {
            "after_sales": ["售后", "退款", "举证"],
            "ticket": ["工单", "平台工单"],
            "appeal": ["申诉", "复议"],
            "work_order": ["工单"],
        }
        for phrase in defaults.get(resource, []):
            _push(phrase)

        seen = set()
        out: List[str] = []
        for phrase in candidates:
            key = phrase.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(phrase)
            if len(out) >= max(1, min(int(limit or 12), 20)):
                break
        return out

    def _capture_workbench_learning(
        self,
        *,
        item: Dict[str, Any],
        actor: str,
        source_kind: str = "workbench_advance_learn",
        note: Optional[str] = None,
        hermes_assist: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Create proposal-only feedback/proposal/memory candidates from workbench state.

        Optional hermes_assist may refine title/rationale/proposed_content/memory only.
        Never auto-publishes; never mutates platform state.
        """
        if not self._learning_enabled():
            return {}
        draft = str((item or {}).get("draft_text") or "").strip()
        result_note = str((item or {}).get("result_note") or "").strip()
        if not draft and not str(note or "").strip() and not result_note:
            return {}
        suggestion = (item or {}).get("ai_suggestion") if isinstance((item or {}).get("ai_suggestion"), dict) else {}
        ai_draft = str(
            (suggestion or {}).get("draft_text")
            or (suggestion or {}).get("next_action")
            or ""
        ).strip()
        shop_id = str((item or {}).get("shop_id") or (item or {}).get("shop_raw_id") or "")
        resource_type = str((item or {}).get("resource_type") or "")
        external_id = str((item or {}).get("external_id") or "")
        title_hint = str((item or {}).get("title") or external_id or resource_type)[:40]
        try:
            from database.memory_service import AgentMemoryService

            governance = self._governance()
            feedback = governance.add_feedback(
                {
                    "shop_id": shop_id or None,
                    "feedback_type": source_kind,
                    "original_reply": ai_draft or None,
                    "corrected_reply": draft or str(note or "").strip() or None,
                    "metadata": {
                        "source": "workbench",
                        "resource_type": resource_type,
                        "external_id": external_id,
                        "collaboration_tier": (item or {}).get("collaboration_tier")
                        or (suggestion or {}).get("collaboration_tier"),
                        "category": (suggestion or {}).get("category"),
                        "workflow_status": (item or {}).get("workflow_status"),
                        "mode": source_kind,
                    },
                },
                actor=actor,
            )
            result: Dict[str, Any] = {
                "feedback_id": feedback.get("id"),
                "proposal_id": None,
                "proposal_status": None,
                "memory_id": None,
            }
            title_line = (item or {}).get("title") or ""
            result_note = str((item or {}).get("result_note") or "").strip()
            workflow_status = str((item or {}).get("workflow_status") or "").strip()
            proposed = "\n".join(
                [
                    "# 工作台执行步骤沉淀 Skill",
                    "",
                    "## 资源",
                    f"- 类型：{resource_type}",
                    f"- 外部ID：{external_id}",
                    f"- 标题：{title_line}",
                    f"- 来源：{source_kind}",
                    f"- 系统内结果阶段：{workflow_status or '（未标注）'}",
                    "",
                    "## AI 建议摘录",
                    ai_draft or "（无 AI 草稿）",
                    "",
                    "## 当前处理草稿",
                    draft or "（无草稿）",
                    "",
                    "## 官方结果备注",
                    result_note or "（无）",
                    "",
                    "## 操作备注",
                    str(note or "").strip() or "（无）",
                    "",
                    "## 约束",
                    "- 仅生成内部草稿与建议，禁止自动提交平台售后/工单/申诉",
                    "- 学习提案仅 pending_review，须人工审核后发布",
                    "- 高风险事项必须人工拍板",
                    "- 不得编造证据、时效与赔付承诺",
                    "",
                ]
            )
            proposal_title = f"工作台执行沉淀：{title_hint}"[:255]
            proposal_rationale = (
                "售后工作台推进 learn 步骤后生成的候选 Skill，仅供审核；"
                "不会自动写入生产 Prompt/Skill，也不会提交平台。"
            )
            memory_title = f"工作台SOP：{resource_type}:{title_hint}"[:255]
            memory_content = "\n".join(
                [
                    f"资源类型 {resource_type} / {external_id}",
                    "处理草稿：",
                    (draft or str(note or "").strip())[:1500],
                ]
            )
            assist = hermes_assist if isinstance(hermes_assist, dict) else {}
            if assist:
                assist_title = str(assist.get("title") or assist.get("skill_title") or "").strip()
                assist_rationale = str(assist.get("rationale") or "").strip()
                assist_proposed = str(assist.get("proposed_content") or "").strip()
                assist_mem_title = str(assist.get("memory_title") or "").strip()
                assist_mem_content = str(assist.get("memory_content") or "").strip()
                if assist_title:
                    proposal_title = assist_title[:255]
                if assist_rationale:
                    proposal_rationale = (
                        assist_rationale[:4000]
                        + "\n\n（Hermes 辅助生成，proposal-only，须人工审核后发布；永不 auto_publish）"
                    )[:8000]
                if assist_proposed:
                    # Keep safety constraints even when Hermes rewrites the body.
                    proposed = "\n".join(
                        [
                            assist_proposed[:90000],
                            "",
                            "## 约束",
                            "- 仅生成内部草稿与建议，禁止自动提交平台售后/工单/申诉",
                            "- 学习提案仅 pending_review，须人工审核后发布",
                            "- 高风险事项必须人工拍板",
                            "- 不得编造证据、时效与赔付承诺",
                            "- Hermes 辅助输出未自动发布",
                            "",
                        ]
                    )
                if assist_mem_title:
                    memory_title = assist_mem_title[:255]
                if assist_mem_content:
                    memory_content = assist_mem_content[:8000]
            trigger_phrases = self._infer_workbench_skill_triggers(
                item,
                note=note,
                hermes_assist=assist,
            )
            if trigger_phrases:
                proposal_rationale = (
                    str(proposal_rationale or "").rstrip()
                    + "\n\n建议触发词（人工发布后用于二次命中排序，不自动发布）："
                    + "、".join(trigger_phrases[:8])
                )[:8000]

            proposal = governance.create_proposal(
                {
                    "proposal_type": "skill",
                    "title": proposal_title,
                    "rationale": proposal_rationale,
                    "current_content": (ai_draft or "")[:100000] or None,
                    "proposed_content": proposed[:100000],
                    "evidence": [
                        {
                            "kind": source_kind,
                            "source": "workbench",
                            "shop_id": shop_id,
                            "resource_type": resource_type,
                            "external_id": external_id,
                            "feedback_id": feedback.get("id"),
                            "collaboration_tier": (item or {}).get("collaboration_tier"),
                            "trigger_phrases": trigger_phrases,
                            "proposal_only": True,
                            "auto_publish": False,
                        }
                    ],
                },
                actor=f"workbench:{actor}",
            )
            if proposal.get("status") == "pending_review":
                result["proposal_id"] = proposal.get("id")
                result["proposal_status"] = proposal.get("status")

            db = getattr(governance, "db_manager", None)
            memory_service = AgentMemoryService(database_manager=db) if db is not None else AgentMemoryService()
            memory = memory_service.upsert_from_correction(
                shop_id=shop_id or None,
                buyer_uid=None,
                title=memory_title,
                content=memory_content,
                actor=f"workbench:{actor}",
                memory_type="shop_sop",
                source="workbench_learning",
                enabled=False,
                metadata={
                    "resource_type": resource_type,
                    "external_id": external_id,
                    "feedback_id": feedback.get("id"),
                    "source_kind": source_kind,
                    "hermes_assisted": bool(assist),
                    "trigger_phrases": trigger_phrases,
                    "proposal_only": True,
                },
            )
            if memory:
                result["memory_id"] = memory.get("id")
            return result
        except Exception as exc:
            logger.warning("workbench advance learning capture failed: %s", type(exc).__name__)
            return {}

    def _execution_plan_persist_payload(
        self,
        plan: Dict[str, Any],
        suggestion: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        suggestion = suggestion if isinstance(suggestion, dict) else {}
        return {
            "summary": plan.get("summary"),
            "objective": plan.get("objective"),
            "collaboration_tier": plan.get("collaboration_tier"),
            "collaboration_tier_label": plan.get("collaboration_tier_label"),
            "next_operator_action": plan.get("next_operator_action"),
            "current_step_id": plan.get("current_step_id"),
            "progress": plan.get("progress"),
            "last_event": plan.get("last_event"),
            "last_event_at": plan.get("last_event_at"),
            "steps": plan.get("steps") or [],
            "generated_by": plan.get("generated_by"),
            "generated_at": plan.get("generated_at"),
            "auto_executable": False,
            "platform_auto_submit": False,
            "proposal_only_learning": True,
            "requires_human_confirmation": True,
            "runtime_hits": plan.get("runtime_hits") if isinstance(plan.get("runtime_hits"), dict) else None,
            "shared_persona": plan.get("shared_persona")
            if isinstance(plan.get("shared_persona"), dict)
            else suggestion.get("shared_persona"),
            "last_execution": plan.get("last_execution")
            if isinstance(plan.get("last_execution"), dict)
            else None,
            "last_pipeline": plan.get("last_pipeline")
            if isinstance(plan.get("last_pipeline"), dict)
            else None,
        }

    def _decorate_execution_plan_runtime(
        self,
        plan: Dict[str, Any],
        *,
        item: Optional[Dict[str, Any]] = None,
        event: str = "plan_created",
        actor: str = "system",
        step_id: Optional[str] = None,
        note: Optional[str] = None,
        learning: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Attach/update step status for governed runtime progress."""
        out = dict(plan or {})
        item = item if isinstance(item, dict) else {}
        steps = [dict(s) for s in (out.get("steps") or []) if isinstance(s, dict)]
        if not steps:
            out["steps"] = []
            out["progress"] = {"done": 0, "total": 0, "percent": 0}
            out["current_step_id"] = None
            return out

        workflow = str(item.get("workflow_status") or out.get("source_item", {}).get("workflow_status") or "new")
        # Plan payload often carries a *suggested* draft that has not been applied yet.
        # For plan_created, only item-level draft counts as "already ready" so agent draft
        # steps remain executable (esp. seed_draft=False run-until-human pipelines).
        item_draft = str(item.get("draft_text") or "").strip()
        plan_draft = str(out.get("draft_text") or "").strip()
        if event in {"plan_created"}:
            has_draft = bool(item_draft)
        else:
            has_draft = bool(item_draft or plan_draft)
        evidence = item.get("evidence_checklist") if isinstance(item.get("evidence_checklist"), list) else []
        evidence_done = bool(evidence) and all(bool((e or {}).get("checked")) for e in evidence if isinstance(e, dict))
        learning = learning if isinstance(learning, dict) else {}
        learning_ok = bool(learning.get("proposal_id") or learning.get("feedback_id") or learning.get("memory_id"))

        # Seed statuses from existing values.
        for step in steps:
            status = str(step.get("status") or "pending").strip()
            if status not in self.EXEC_STEP_STATUSES:
                status = "pending"
            step["status"] = status
            step["status_label"] = self.EXEC_STEP_STATUS_LABELS.get(status, status)

        def mark_done(step: Dict[str, Any], *, reason: str = "") -> None:
            step["status"] = "done"
            step["status_label"] = self.EXEC_STEP_STATUS_LABELS["done"]
            step["completed_at"] = datetime.now().isoformat()
            step["completed_by"] = str(actor or "system")[:80]
            if reason:
                step["completion_note"] = str(reason)[:500]

        def mark_active(step: Dict[str, Any]) -> None:
            step["status"] = "active"
            step["status_label"] = self.EXEC_STEP_STATUS_LABELS["active"]

        # Event-driven completions.
        if event in {"plan_created", "draft_ready"}:
            for step in steps:
                kind = str(step.get("kind") or "")
                if kind == "verify" and (evidence_done or has_draft or workflow not in {"new", ""}):
                    mark_done(step, reason="事实/举证已具备或草稿已生成")
                elif kind == "draft" and (has_draft or workflow in {"draft_ready", "awaiting_official", "official_submitted", "closed"}):
                    mark_done(step, reason="处理草稿已就绪")
        if event == "handoff_confirmed" or workflow == "awaiting_official":
            for step in steps:
                kind = str(step.get("kind") or "")
                if kind in {"verify", "draft", "review", "handoff"}:
                    mark_done(step, reason="半自动确认交接完成")
        if event == "result_recorded" or workflow in {"official_submitted", "closed", "ignored"}:
            for step in steps:
                kind = str(step.get("kind") or "")
                if kind in {"verify", "draft", "review", "handoff", "record_result"}:
                    mark_done(step, reason="官方结果已回填")
        if event == "learning_captured" or learning_ok:
            for step in steps:
                if str(step.get("kind") or "") == "learn":
                    mark_done(step, reason="已生成待审学习提案/记忆候选")
        if event == "manual_advance" and step_id:
            for step in steps:
                if str(step.get("id")) == str(step_id):
                    kind = str(step.get("kind") or "")
                    if kind in {"handoff", "record_result"}:
                        continue
                    mark_done(step, reason=note or "操作员内部推进")
                    break

        # Choose single active step: first non-done.
        active_set = False
        for step in steps:
            if step.get("status") == "done":
                continue
            if not active_set:
                mark_active(step)
                active_set = True
            else:
                if step.get("status") != "blocked":
                    step["status"] = "pending"
                    step["status_label"] = self.EXEC_STEP_STATUS_LABELS["pending"]

        done_count = sum(1 for s in steps if s.get("status") == "done")
        total = len(steps)
        percent = int(round((done_count / total) * 100)) if total else 0
        current = next((s for s in steps if s.get("status") == "active"), None)
        out["steps"] = steps
        out["current_step_id"] = (current or {}).get("id")
        out["progress"] = {
            "done": done_count,
            "total": total,
            "percent": percent,
            "current_title": (current or {}).get("title"),
            "current_kind": (current or {}).get("kind"),
        }
        out["last_event"] = event
        out["last_event_at"] = datetime.now().isoformat()
        out["last_event_actor"] = str(actor or "system")[:80]
        out["auto_executable"] = False
        out["platform_auto_submit"] = False
        out["proposal_only_learning"] = True
        # Refresh next operator action from active step.
        if current:
            out["next_operator_action"] = str(
                current.get("detail") or current.get("title") or out.get("next_operator_action") or ""
            )[:500]
        return out

    def _governance(self):
        if self._governance_service is not None:
            return self._governance_service
        from database.agent_governance_service import AgentGovernanceService

        return AgentGovernanceService()

    def _shared_agent_context(
        self,
        *,
        shop_id: Any = None,
        buyer_uid: Any = None,
        query: str = "",
        record_hits: bool = False,
        hit_surface: str = "shared_context",
    ) -> Dict[str, Any]:
        """Same reviewed prompt/skill/memory foundation as auto-reply (fail-closed)."""
        try:
            from database.agent_context import build_shared_agent_context
            from database.memory_service import AgentMemoryService

            governance = self._governance()
            memory_service = None
            # Prefer the same DB as injected governance so workbench/diagnosis
            # see the same reviewed skills & memories as Agent settings.
            db = getattr(governance, "db_manager", None) if governance is not None else None
            if db is not None:
                memory_service = AgentMemoryService(database_manager=db)

            return build_shared_agent_context(
                shop_id=shop_id,
                buyer_uid=buyer_uid,
                query=query,
                governance_service=governance,
                memory_service=memory_service,
                record_hits=record_hits,
                hit_surface=hit_surface,
            )
        except Exception as exc:
            logger.debug("shared agent context unavailable: %s", exc)
            return {
                "shop_id": None if not shop_id or str(shop_id) in {"", "all"} else str(shop_id),
                "buyer_uid": str(buyer_uid) if buyer_uid else None,
                "query": str(query or "")[:300],
                "prompt": {},
                "skills": [],
                "memories": [],
                "skills_text": "",
                "memories_text": "",
                "persona_summary": "default-rules",
            }

    @staticmethod
    def _learning_enabled() -> bool:
        try:
            from config import config as app_config

            return bool(app_config.get("learning.enabled", True))
        except Exception:
            return True

    @staticmethod
    def _finding_code_base(code: Any) -> str:
        raw = str(code or "").strip()
        return raw.split(":", 1)[0] if raw else ""

    def _proposal_eligible(self, finding: Dict[str, Any]) -> bool:
        if not finding or finding.get("code") in {None, "", "healthy"}:
            return False
        return self._finding_code_base(finding.get("code")) in self.LEARNING_PROPOSAL_CODES

    def _has_open_diagnosis_proposal(
        self,
        *,
        governance: Any,
        finding_code: str,
        shop_id: Optional[str],
    ) -> bool:
        """Dedupe by finding_code (+ shop when present) among pending_review proposals."""
        try:
            pending = governance.list_proposals(status="pending_review")
        except Exception:
            return False
        shop_key = None if not shop_id or shop_id == "all" else str(shop_id)
        for proposal in pending or []:
            evidence = proposal.get("evidence") or []
            if not isinstance(evidence, list):
                continue
            for item in evidence:
                if not isinstance(item, dict):
                    continue
                if item.get("kind") != "diagnosis":
                    continue
                if str(item.get("finding_code") or "") != str(finding_code):
                    continue
                ev_shop = item.get("shop_id")
                if shop_key and ev_shop and str(ev_shop) != shop_key:
                    continue
                return True
        return False

    def _build_learning_proposal_payload(
        self,
        finding: Dict[str, Any],
        *,
        shop_id: str,
        diagnosis_id: Any,
    ) -> Optional[Dict[str, Any]]:
        """Local deterministic templates — no Hermes required, proposal_only."""
        code = str(finding.get("code") or "").strip()
        base = self._finding_code_base(code)
        if base not in self.LEARNING_PROPOSAL_CODES:
            return None

        title = str(finding.get("title") or code).strip()
        reason = str(finding.get("reason") or "").strip()
        action = str(finding.get("action") or "").strip()
        draft = str(finding.get("draft") or "").strip()
        tier = str(finding.get("collaboration_tier") or "semi_auto")
        category = str(finding.get("category") or "operations")
        finding_shop = finding.get("shop_id") or (None if shop_id == "all" else shop_id)

        templates = {
            "reply_failures": {
                "title": f"Skill 提案：自动回复失败 fail-closed（{title}）",
                "content": (
                    "# Skill：自动回复失败 fail-closed\n\n"
                    "## 触发\n"
                    "- 自动回复链路失败、超时、知识未命中且无法安全作答\n\n"
                    "## 步骤\n"
                    "1. 不向买家发送不确定或空回复\n"
                    "2. 标记会话转人工，并记录失败原因（模型/知识/连接）\n"
                    "3. 给内部待办：补齐知识或修复 runtime 后回归\n"
                    "4. 对买家仅在有标准话术时发送「稍等，已为您转接人工」\n\n"
                    "## 成功标准\n"
                    "- 无胡编回复\n"
                    "- 失败可审计\n"
                    "- 转人工原因可统计\n"
                ),
            },
            "high_transfer": {
                "title": f"Skill 提案：高频转人工覆盖（{title}）",
                "content": (
                    "# Skill：高频转人工问题沉淀\n\n"
                    "## 触发\n"
                    "- 转人工占比偏高，或同一问题反复转人工\n\n"
                    "## 步骤\n"
                    "1. 导出近窗转人工 Top 问题\n"
                    "2. 区分：可知识化售前 / 必须人工售后 / 风险敏感\n"
                    "3. 为可知识化问题写触发短语 + 标准答法 + 必查工具\n"
                    "4. 仍高风险的保持 human_ai，不降级为 auto\n\n"
                    "## 成功标准\n"
                    "- 高频问题有明确 Skill 或知识条目\n"
                    "- 转人工率下降且无错误自动答复\n"
                ),
            },
            "slow_reply": {
                "title": f"Skill 提案：3 分钟回复率提升（{title}）",
                "content": (
                    "# Skill：常见问快速命中\n\n"
                    "## 触发\n"
                    "- 本地 3 分钟回复率偏低（本地口径，非官方分）\n\n"
                    "## 步骤\n"
                    "1. 识别最常见售前问法（发货、尺码、活动、物流）\n"
                    "2. 优先关键词/知识命中，缩短模型超时路径\n"
                    "3. 对可自动场景直接答复；不确定立即转人工\n"
                    "4. 检查 runtime 队列与连接健康\n\n"
                    "## 成功标准\n"
                    "- 常见问自动命中率上升\n"
                    "- 慢回复会话下降且无胡编\n"
                ),
            },
            "service_score_low": {
                "title": f"Skill 提案：服务分改进话术（{title}）",
                "content": (
                    "# Skill：服务体验改进话术\n\n"
                    "## 触发\n"
                    "- 经典 DSR 服务分偏低（有源数据，非估算）\n\n"
                    "## 步骤\n"
                    "1. 复盘差评与慢回复会话样本\n"
                    "2. 统一致歉 + 核实 + 给下一步时间点的回复结构\n"
                    "3. 敏感售后保持人工确认，不自动承诺退款金额\n"
                    "4. 沉淀高频安抚与补偿说明到知识库（审核后发布）\n\n"
                    "## 成功标准\n"
                    "- 差评相关会话有标准处理清单\n"
                    "- 无未经审核的政策承诺\n"
                ),
            },
            "logistics_score_low": {
                "title": f"Skill 提案：物流异常安抚与核对（{title}）",
                "content": (
                    "# Skill：物流异常安抚\n\n"
                    "## 触发\n"
                    "- 经典 DSR 物流分偏低，或买家咨询延迟发货/揽收异常\n\n"
                    "## 步骤\n"
                    "1. 先核对订单发货与物流轨迹，不猜测\n"
                    "2. 明确告知当前状态与预计下一节点\n"
                    "3. 超时/丢件类进入售后半自动草稿，人工确认后官方提交\n"
                    "4. 汇总延迟发货根因给运营待办\n\n"
                    "## 成功标准\n"
                    "- 物流答复有轨迹依据\n"
                    "- 高风险补偿不自动执行\n"
                ),
            },
        }
        template = templates.get(base)
        if not template:
            return None

        rationale_parts = [
            f"来源：店铺诊断 finding `{code}`。",
            reason,
            f"建议动作：{action}" if action else "",
            f"协作层级建议：{tier}；类别：{category}。",
            "本提案由规则模板生成，仅供审核；不会自动写入生产 Prompt/Skill/知识。",
        ]
        rationale = "\n".join(p for p in rationale_parts if p)
        proposed = template["content"]
        if draft:
            proposed = proposed + f"\n## 诊断草稿摘录\n{draft}\n"
        if action:
            proposed = proposed + f"\n## 诊断建议动作\n{action}\n"

        evidence = [
            {
                "kind": "diagnosis",
                "diagnosis_id": diagnosis_id,
                "finding_code": code,
                "finding_code_base": base,
                "shop_id": finding_shop,
                "category": category,
                "priority": finding.get("priority"),
                "collaboration_tier": tier,
            }
        ]
        # Keep original finding evidence as secondary refs (capped).
        for item in (finding.get("evidence") or [])[:5]:
            if isinstance(item, dict):
                evidence.append({"kind": "diagnosis_metric", **item})
            else:
                evidence.append({"kind": "diagnosis_metric", "value": item})

        return {
            "proposal_type": "skill",
            "title": template["title"][:255],
            "rationale": rationale[:12000],
            "proposed_content": proposed[:100000],
            "evidence": evidence,
            "current_content": "",
        }

    def _create_learning_proposals_from_findings(
        self,
        *,
        findings: List[Dict[str, Any]],
        shop_id: str,
        diagnosis_id: Any,
        actor: str,
    ) -> List[Dict[str, Any]]:
        governance = self._governance()
        created: List[Dict[str, Any]] = []
        seen_codes: set[str] = set()
        for finding in findings or []:
            if not self._proposal_eligible(finding):
                continue
            code = str(finding.get("code") or "").strip()
            if not code or code in seen_codes:
                continue
            seen_codes.add(code)
            finding_shop = finding.get("shop_id") or (None if shop_id == "all" else shop_id)
            if self._has_open_diagnosis_proposal(
                governance=governance,
                finding_code=code,
                shop_id=str(finding_shop) if finding_shop else shop_id,
            ):
                continue
            payload = self._build_learning_proposal_payload(
                finding,
                shop_id=shop_id,
                diagnosis_id=diagnosis_id,
            )
            if not payload:
                continue
            proposal = governance.create_proposal(payload, actor=str(actor or "system")[:80])
            # Hard invariant: learning is proposal-only.
            if proposal.get("status") != "pending_review":
                logger.warning(
                    "diagnosis proposal status unexpected: %s", proposal.get("status")
                )
                continue
            created.append(proposal)
        return created

    def _summarize(self, findings: List[Dict[str, Any]], summary: Dict[str, Any], commerce: Dict[str, Any]) -> str:

        actionable = [f for f in findings if f.get("code") != "healthy"]
        if not actionable:
            return (
                f"近窗消息 {summary.get('inbound') or 0} 条，售后/工单数据 "
                f"{int(commerce.get('after_sales') or 0) + int(commerce.get('tickets') or 0)} 条，运行平稳。"
            )
        top = "；".join(f["title"] for f in actionable[:3])
        return f"发现 {len(actionable)} 项需关注：{top}。"

    @staticmethod
    def _score_for_priority(priority: str) -> int:
        return {"urgent": 100, "high": 80, "medium": 50, "normal": 30, "low": 10}.get(priority, 50)

    @staticmethod
    def _tier_label(tier: Optional[str]) -> str:
        return {
            "auto": "自动",
            "semi_auto": "半自动",
            "human_ai": "人工+AI建议",
        }.get(str(tier or ""), str(tier or "—"))

    def _diagnosis_dict(self, row: ShopDiagnosisRun) -> Dict[str, Any]:
        return {
            "id": row.id,
            "shop_id": row.shop_raw_id,
            "status": row.status,
            "source": row.source,
            "summary": row.summary,
            "findings": _loads(row.findings_json, []),
            "metrics_snapshot": _loads(row.metrics_snapshot_json, {}),
            "actor": row.actor,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }

    def _action_dict(self, row: ActionItem) -> Dict[str, Any]:
        return {
            "id": row.id,
            "shop_id": row.shop_raw_id,
            "title": row.title,
            "description": row.description,
            "category": row.category,
            "collaboration_tier": row.collaboration_tier,
            "collaboration_tier_label": self._tier_label(row.collaboration_tier),
            "status": row.status,
            "priority": row.priority,
            "priority_score": row.priority_score,
            "suggested_action": row.suggested_action,
            "draft_text": row.draft_text,
            "evidence": _loads(row.evidence_json, []),
            "source_type": row.source_type,
            "source_id": row.source_id,
            "assignee": row.assignee,
            "due_at": _iso(row.due_at),
            "resolved_at": _iso(row.resolved_at),
            "created_by": row.created_by,
            "updated_by": row.updated_by,
            "created_at": _iso(row.created_at),
            "updated_at": _iso(row.updated_at),
        }


diagnosis_service = DiagnosisService()
