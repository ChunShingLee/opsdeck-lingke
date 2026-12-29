"""订单、售后、工单、申诉与内部处理工作台的脱敏持久化服务。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Type

from sqlalchemy import or_

from database import db_manager
from database.models import (
    AfterSalesCase,
    AppealCase,
    CommerceSyncRun,
    CommerceWorkItem,
    OrderRecord,
    ServiceTicket,
)


def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if isinstance(value, datetime) else None


# 售后自动分诊：配置缺失时使用的内置原因白名单（与 config.AutoTriageConfig 默认一致）。
DEFAULT_AUTO_TRIAGE_REASONS = [
    "七天无理由", "不想要了", "拍错", "多拍", "协商一致",
    "未按约定时间发货", "缺货", "漏发", "发错货",
]


def _copy_fields(row: Any, data: Dict[str, Any], fields: Iterable[str]) -> None:
    for field in fields:
        if field in data:
            setattr(row, field, data[field])


def _json_obj(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _json_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _display_status(name: Any, code: Any, label: str) -> str:
    """Prefer the platform label while retaining an honest fallback for raw codes."""
    name_text = str(name).strip() if name is not None else ""
    if name_text:
        return name_text
    code_text = str(code).strip() if code is not None else ""
    if code_text:
        return f"{label}（代码 {code_text}）"
    return "未知"


class CommerceService:
    WORKFLOW_STATUSES = {
        "new", "collecting_evidence", "draft_ready", "awaiting_official",
        "official_submitted", "closed", "ignored",
    }
    # Post-handoff in-system outcomes only; never implies platform mutation.
    RESULT_STATUSES = {"official_submitted", "closed", "ignored"}
    RESOURCE_TYPES = {"after_sales", "ticket", "appeal", "reconsideration"}
    PRIORITY_LEVELS = {"urgent", "high", "medium", "normal", "low"}
    OFFICIAL_ROUTES = {
        "after_sales": "/aftersales/aftersale_list",
        "ticket": "/aftersales/work_order/list",
        "appeal": "/orders/appeals/aftersale/order",
        "reconsideration": "/orders/appeals/aftersale/order",
    }
    DEFAULT_EVIDENCE = {
        "after_sales": ["订单与售后事实", "客服聊天记录", "物流或签收凭证", "商品/质检材料", "退款金额核对"],
        "ticket": ["平台工单原文", "对应平台规则", "客服处理记录", "履约或物流凭证", "拟回复说明"],
        "appeal": ["申诉理由", "对应平台规则", "订单与售后证据", "图片/视频材料", "申诉金额核对"],
        "reconsideration": ["原申诉与驳回原因", "新增规则依据", "补充订单证据", "新增图片/视频材料", "复议金额核对"],
    }

    MODEL_FIELDS = {
        OrderRecord: (
            "status", "status_name", "shipping_status", "shipping_status_name", "delivery_status",
            "delivery_status_name", "fulfillment_status", "fulfillment_status_name", "risk_status",
            "risk_status_name", "group_status", "group_status_name", "goods_id", "goods_name",
            "goods_spec", "goods_quantity", "goods_amount",
            "shipping_amount", "buyer_alias", "province", "tracking_number", "outer_goods_id", "outer_sku_id",
            "ordered_at", "created_at_source", "synced_at",
        ),
        AfterSalesCase: (
            "order_external_id", "ticket_external_id", "case_type", "type_name", "status", "status_name", "title",
            "reason_code", "reason", "refund_amount", "coupon_amount", "order_amount", "received_amount",
            "goods_name", "goods_spec", "goods_quantity", "thumb_url", "merchant_shipping_status",
            "reverse_tracking_number", "remaining_seconds", "deadline_at", "deadline_action", "available_actions",
            "merchant_remark", "merchant_remark_tag", "opened_at", "closed_at", "synced_at",
        ),
        ServiceTicket: (
            "order_external_id", "business_type", "business_type_name", "problem_type", "title", "status",
            "display_status", "service_domain", "service_domain_name", "goods_name", "thumb_url", "punished",
            "deadline_at", "hide_countdown",
            "opened_at", "synced_at",
        ),
        AppealCase: (
            "appeal_kind", "order_external_id", "after_sales_external_id", "ticket_external_id",
            "after_sales_type", "after_sales_status", "after_sales_status_name", "reason_code", "reason",
            "goods_name", "goods_spec",
            "thumb_url", "refund_amount", "received_amount", "cargo_appeal_amount", "freight_appeal_amount",
            "remaining_seconds", "deadline_at", "precheck_result", "hidden", "temporarily_unavailable",
            "low_pass_rate", "reconsideration", "evidence_required", "refunded_at", "synced_at",
        ),
    }

    def _upsert(self, model: Type[Any], shop_id: str, records: Iterable[Dict[str, Any]]) -> int:
        stored = 0
        now = datetime.now()
        with db_manager.session_scope() as session:
            for data in records:
                external_id = str(data.get("external_id") or "").strip()
                if not external_id:
                    continue
                row = session.query(model).filter(
                    model.shop_raw_id == str(shop_id), model.external_id == external_id
                ).first()
                if row is None:
                    row = model(shop_raw_id=str(shop_id), external_id=external_id)
                    session.add(row)
                payload = dict(data)
                payload["synced_at"] = payload.get("synced_at") or now
                if model is AfterSalesCase and isinstance(payload.get("available_actions"), (list, dict)):
                    payload["available_actions"] = json.dumps(payload["available_actions"], ensure_ascii=False)
                _copy_fields(row, payload, self.MODEL_FIELDS[model])
                stored += 1
        return stored

    def upsert_orders(self, shop_id: str, records: Iterable[Dict[str, Any]]) -> int:
        return self._upsert(OrderRecord, shop_id, records)

    def upsert_after_sales(self, shop_id: str, records: Iterable[Dict[str, Any]]) -> int:
        return self._upsert(AfterSalesCase, shop_id, records)

    def upsert_tickets(self, shop_id: str, records: Iterable[Dict[str, Any]]) -> int:
        return self._upsert(ServiceTicket, shop_id, records)

    def upsert_appeals(self, shop_id: str, records: Iterable[Dict[str, Any]]) -> int:
        return self._upsert(AppealCase, shop_id, records)

    def record_sync(
        self, shop_id: str, resource_type: str, *, fetched: int, stored: int,
        status: str = "success", error: Optional[str] = None, started_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        with db_manager.session_scope() as session:
            row = CommerceSyncRun(
                shop_raw_id=str(shop_id), resource_type=resource_type, status=status,
                fetched_count=max(0, int(fetched)), stored_count=max(0, int(stored)),
                error_message=(str(error)[:1000] if error else None),
                started_at=started_at or datetime.now(), finished_at=datetime.now(),
            )
            session.add(row)
            session.flush()
            return {"id": row.id, "status": row.status, "fetched": row.fetched_count, "stored": row.stored_count}

    @staticmethod
    def _scope(query, model, allowed_shop_ids: Optional[Iterable[str]], shop_id: Optional[str]):
        if allowed_shop_ids is not None:
            allowed = [str(x) for x in allowed_shop_ids]
            query = query.filter(model.shop_raw_id.in_(allowed)) if allowed else query.filter(False)
        if shop_id and shop_id != "all":
            query = query.filter(model.shop_raw_id == str(shop_id))
        return query

    def list_orders(self, *, allowed_shop_ids=None, shop_id=None, status=None, query_text=None, limit=200):
        with db_manager.session_scope() as session:
            q = self._scope(session.query(OrderRecord), OrderRecord, allowed_shop_ids, shop_id)
            if status:
                q = q.filter(OrderRecord.status == str(status))
            if query_text:
                term = f"%{str(query_text).strip()}%"
                q = q.filter(or_(OrderRecord.external_id.like(term), OrderRecord.goods_name.like(term), OrderRecord.buyer_alias.like(term)))
            rows = q.order_by(OrderRecord.ordered_at.desc(), OrderRecord.updated_at.desc()).limit(min(max(int(limit), 1), 1000)).all()
            return [self._order_dict(row) for row in rows]

    def list_after_sales(self, *, allowed_shop_ids=None, shop_id=None, status=None, query_text=None, limit=200):
        with db_manager.session_scope() as session:
            q = self._scope(session.query(AfterSalesCase), AfterSalesCase, allowed_shop_ids, shop_id)
            if status:
                q = q.filter(AfterSalesCase.status == str(status))
            if query_text:
                term = f"%{str(query_text).strip()}%"
                q = q.filter(or_(AfterSalesCase.external_id.like(term), AfterSalesCase.order_external_id.like(term), AfterSalesCase.goods_name.like(term)))
            rows = q.order_by(AfterSalesCase.deadline_at.asc(), AfterSalesCase.updated_at.desc()).limit(min(max(int(limit), 1), 1000)).all()
            return [self._after_sales_dict(row) for row in rows]

    def list_tickets(self, *, allowed_shop_ids=None, shop_id=None, status=None, query_text=None, limit=200):
        with db_manager.session_scope() as session:
            q = self._scope(session.query(ServiceTicket), ServiceTicket, allowed_shop_ids, shop_id)
            if status:
                q = q.filter(ServiceTicket.status == str(status))
            if query_text:
                term = f"%{str(query_text).strip()}%"
                q = q.filter(or_(ServiceTicket.external_id.like(term), ServiceTicket.order_external_id.like(term), ServiceTicket.title.like(term)))
            rows = q.order_by(ServiceTicket.deadline_at.asc(), ServiceTicket.updated_at.desc()).limit(min(max(int(limit), 1), 1000)).all()
            return [self._ticket_dict(row) for row in rows]

    def list_appeals(self, *, allowed_shop_ids=None, shop_id=None, kind=None, query_text=None, limit=200):
        with db_manager.session_scope() as session:
            q = self._scope(session.query(AppealCase), AppealCase, allowed_shop_ids, shop_id)
            if kind:
                q = q.filter(AppealCase.appeal_kind == str(kind))
            if query_text:
                term = f"%{str(query_text).strip()}%"
                q = q.filter(or_(AppealCase.external_id.like(term), AppealCase.order_external_id.like(term), AppealCase.goods_name.like(term)))
            rows = q.order_by(AppealCase.deadline_at.asc(), AppealCase.updated_at.desc()).limit(min(max(int(limit), 1), 1000)).all()
            return [self._appeal_dict(row) for row in rows]

    @staticmethod
    def _open_queue_runtime_hits_present(suggestion: Dict[str, Any]) -> bool:
        """True when open-queue item recorded runtime skill/memory hits (filter-only)."""
        if not isinstance(suggestion, dict):
            return False
        plan = suggestion.get("execution_plan") if isinstance(suggestion.get("execution_plan"), dict) else {}
        persona = suggestion.get("shared_persona") if isinstance(suggestion.get("shared_persona"), dict) else {}
        hits = None
        if isinstance(plan.get("runtime_hits"), dict):
            hits = plan.get("runtime_hits")
        elif isinstance(persona.get("runtime_hits"), dict):
            hits = persona.get("runtime_hits")
        if not isinstance(hits, dict):
            return False
        skills = hits.get("skills") if isinstance(hits.get("skills"), list) else []
        memories = hits.get("memories") if isinstance(hits.get("memories"), list) else []
        skill_names = hits.get("skill_names") if isinstance(hits.get("skill_names"), list) else []
        memory_titles = hits.get("memory_titles") if isinstance(hits.get("memory_titles"), list) else []
        skill_count = hits.get("skill_count")
        if skill_count is None:
            skill_count = hits.get("skill_hit_total")
        memory_count = hits.get("memory_count")
        if memory_count is None:
            memory_count = hits.get("memory_hit_total")
        try:
            skill_n = int(skill_count or 0)
        except (TypeError, ValueError):
            skill_n = 0
        try:
            mem_n = int(memory_count or 0)
        except (TypeError, ValueError):
            mem_n = 0
        return bool(skills or memories or skill_names or memory_titles or skill_n > 0 or mem_n > 0)

    @staticmethod
    def _open_queue_suggestion_flags(ai_suggestion_json: Any) -> Dict[str, bool]:
        """Filter-only flags for open-queue summary chips (never platform submit)."""
        suggestion = _json_obj(ai_suggestion_json)
        if not suggestion:
            return {"ai_suggested": False, "second_hit": False, "runtime_hits": False}
        persona = suggestion.get("shared_persona") if isinstance(suggestion.get("shared_persona"), dict) else {}
        return {
            "ai_suggested": True,
            "second_hit": bool(persona.get("skill_sop_injected")),
            "runtime_hits": CommerceService._open_queue_runtime_hits_present(suggestion),
        }

    def summary(self, *, allowed_shop_ids=None, shop_id=None) -> Dict[str, int]:
        now = datetime.now()
        with db_manager.session_scope() as session:
            def count(model, *filters):
                q = self._scope(session.query(model), model, allowed_shop_ids, shop_id)
                for item in filters:
                    q = q.filter(item)
                return q.count()
            # Open queue matches workbench filter "open" (includes new).
            # "处理中" hub/KPI deep-links must match that filter; never platform submit.
            open_statuses = ["new", "collecting_evidence", "draft_ready", "awaiting_official"]
            work_items_open = count(
                CommerceWorkItem, CommerceWorkItem.workflow_status.in_(open_statuses)
            )
            # Second-hit / AI-suggestion live in ai_suggestion_json (not columns).
            # Bound the open-queue scan and fail closed on parse errors.
            second_hit = 0
            ai_suggested = 0
            runtime_hits = 0
            open_q = self._scope(session.query(CommerceWorkItem), CommerceWorkItem, allowed_shop_ids, shop_id)
            open_rows = (
                open_q.filter(CommerceWorkItem.workflow_status.in_(open_statuses))
                .with_entities(CommerceWorkItem.ai_suggestion_json)
                .limit(2000)
                .all()
            )
            for (raw_suggestion,) in open_rows:
                try:
                    flags = self._open_queue_suggestion_flags(raw_suggestion)
                except Exception:
                    continue
                if flags["ai_suggested"]:
                    ai_suggested += 1
                if flags["second_hit"]:
                    second_hit += 1
                if flags.get("runtime_hits"):
                    runtime_hits += 1
            return {
                "orders": count(OrderRecord),
                "after_sales": count(AfterSalesCase),
                "after_sales_due": count(AfterSalesCase, AfterSalesCase.deadline_at.isnot(None), AfterSalesCase.deadline_at <= now),
                "tickets": count(ServiceTicket),
                "tickets_due": count(ServiceTicket, ServiceTicket.deadline_at.isnot(None), ServiceTicket.deadline_at <= now),
                "appeals": count(AppealCase),
                "appeals_due": count(AppealCase, AppealCase.deadline_at.isnot(None), AppealCase.deadline_at <= now),
                "evidence_required": count(AppealCase, AppealCase.evidence_required.is_(True)),
                "work_items_open": work_items_open,
                # Historical field: now aligned to open filter so 处理中 numbers match deep-link.
                "work_items_in_progress": work_items_open,
                "workbench_awaiting_official": count(
                    CommerceWorkItem, CommerceWorkItem.workflow_status == "awaiting_official"
                ),
                # Open-queue second-hit / AI suggestion / runtime-hits for dashboard deep-links (filter-only).
                "workbench_second_hit": second_hit,
                "workbench_ai_suggested": ai_suggested,
                "workbench_runtime_hits": runtime_hits,
                # Open-queue tier breakdown for dashboard deep-links (filter-only; never platform submit).
                "workbench_tier_auto": count(
                    CommerceWorkItem,
                    CommerceWorkItem.workflow_status.in_(open_statuses),
                    CommerceWorkItem.collaboration_tier == "auto",
                ),
                "workbench_tier_semi_auto": count(
                    CommerceWorkItem,
                    CommerceWorkItem.workflow_status.in_(open_statuses),
                    CommerceWorkItem.collaboration_tier == "semi_auto",
                ),
                "workbench_tier_human_ai": count(
                    CommerceWorkItem,
                    CommerceWorkItem.workflow_status.in_(open_statuses),
                    CommerceWorkItem.collaboration_tier == "human_ai",
                ),
            }

    def latest_sync_overview(self, *, allowed_shop_ids=None, shop_id=None) -> Dict[str, Any]:
        """各交易域最近一次同步摘要；无记录时 status=never，不伪造成功。"""
        resources = ("orders", "after_sales", "tickets", "appeals")
        out: Dict[str, Any] = {}
        with db_manager.session_scope() as session:
            for resource in resources:
                q = session.query(CommerceSyncRun).filter(CommerceSyncRun.resource_type == resource)
                if allowed_shop_ids is not None:
                    allowed = [str(x) for x in allowed_shop_ids]
                    q = q.filter(CommerceSyncRun.shop_raw_id.in_(allowed)) if allowed else q.filter(False)
                if shop_id and shop_id != "all":
                    q = q.filter(CommerceSyncRun.shop_raw_id == str(shop_id))
                row = q.order_by(
                    CommerceSyncRun.id.desc(),
                ).first()
                if not row:
                    out[resource] = {
                        "status": "never",
                        "finished_at": None,
                        "started_at": None,
                        "error": None,
                        "shop_id": None,
                        "fetched": 0,
                        "stored": 0,
                    }
                    continue
                out[resource] = {
                    "status": row.status or "unknown",
                    "finished_at": _iso(row.finished_at or row.started_at),
                    "started_at": _iso(row.started_at),
                    "error": row.error_message,
                    "shop_id": row.shop_raw_id,
                    "fetched": int(row.fetched_count or 0),
                    "stored": int(row.stored_count or 0),
                }
        return out

    def list_workbench(
        self, *, allowed_shop_ids=None, shop_id=None, resource_type=None,
        workflow_status=None, query_text=None, limit=300,
    ) -> List[Dict[str, Any]]:
        if resource_type and resource_type not in self.RESOURCE_TYPES:
            raise ValueError("未知处理资源类型")
        source_rows: List[Dict[str, Any]] = []
        if not resource_type or resource_type == "after_sales":
            source_rows.extend(self._work_source("after_sales", row) for row in self.list_after_sales(allowed_shop_ids=allowed_shop_ids, shop_id=shop_id, limit=1000))
        if not resource_type or resource_type == "ticket":
            source_rows.extend(self._work_source("ticket", row) for row in self.list_tickets(allowed_shop_ids=allowed_shop_ids, shop_id=shop_id, limit=1000))
        if not resource_type or resource_type in {"appeal", "reconsideration"}:
            for row in self.list_appeals(allowed_shop_ids=allowed_shop_ids, shop_id=shop_id, limit=1000):
                kind = "reconsideration" if row.get("reconsideration") or row.get("appeal_kind") == "reconsideration" else "appeal"
                if resource_type and kind != resource_type:
                    continue
                source_rows.append(self._work_source(kind, row))

        with db_manager.session_scope() as session:
            q = self._scope(session.query(CommerceWorkItem), CommerceWorkItem, allowed_shop_ids, shop_id)
            saved = {
                (row.shop_raw_id, row.resource_type, row.external_id): row
                for row in q.all()
            }
            items = [
                self._work_item_dict(source, saved.get((source["shop_id"], source["resource_type"], source["external_id"])))
                for source in source_rows
            ]

        if workflow_status:
            items = [item for item in items if item["workflow_status"] == workflow_status]
        if query_text:
            term = str(query_text).strip().lower()
            items = [
                item for item in items
                if term in " ".join(str(item.get(key) or "") for key in (
                    "external_id", "order_id", "title", "reason", "source_status",
                    "assignee", "next_action", "draft_text", "internal_note",
                )).lower()
            ]
        items.sort(key=lambda item: (-int(item["priority_score"]), item.get("deadline_at") or "9999", item["external_id"]))
        return items[:min(max(int(limit), 1), 1000)]

    def get_work_item(self, shop_id: str, resource_type: str, external_id: str) -> Optional[Dict[str, Any]]:
        rows = self.list_workbench(shop_id=shop_id, resource_type=resource_type, limit=1000)
        return next((row for row in rows if row["external_id"] == str(external_id)), None)

    def save_work_item(
        self, shop_id: str, resource_type: str, external_id: str,
        data: Dict[str, Any], *, actor: str = "local-operator",
    ) -> Dict[str, Any]:
        source = self._load_source(shop_id, resource_type, external_id)
        if source is None:
            raise ValueError("对应的售后、工单、申诉或复议记录不存在")
        status = str(data.get("workflow_status") or "new")
        if status not in self.WORKFLOW_STATUSES:
            raise ValueError("无效的处理阶段")
        priority_override = str(data.get("priority_override") or "").strip() or None
        if priority_override and priority_override not in self.PRIORITY_LEVELS:
            raise ValueError("无效的优先级")
        evidence = self._normalize_evidence(data.get("evidence_checklist"), resource_type)
        actor_name = str(actor or "local-operator")[:80]
        with db_manager.session_scope() as session:
            row = session.query(CommerceWorkItem).filter(
                CommerceWorkItem.shop_raw_id == str(shop_id),
                CommerceWorkItem.resource_type == resource_type,
                CommerceWorkItem.external_id == str(external_id),
            ).first()
            if row is None:
                row = CommerceWorkItem(
                    shop_raw_id=str(shop_id), resource_type=resource_type,
                    external_id=str(external_id), created_by=actor_name,
                )
                session.add(row)
            row.order_external_id = source.get("order_id")
            row.workflow_status = status
            row.priority_override = priority_override
            row.priority_score = self._priority(source, priority_override)[1]
            row.assignee = str(data.get("assignee") or "").strip()[:120] or None
            row.next_action = str(data.get("next_action") or "").strip()[:500] or None
            row.draft_text = str(data.get("draft_text") or "").strip()[:12000] or None
            row.internal_note = str(data.get("internal_note") or "").strip()[:12000] or None
            row.evidence_checklist = json.dumps(evidence, ensure_ascii=False)
            if "ai_suggestion" in data or "ai_suggestion_json" in data:
                suggestion = data.get("ai_suggestion")
                if suggestion is None and data.get("ai_suggestion_json") is not None:
                    suggestion = data.get("ai_suggestion_json")
                if isinstance(suggestion, str):
                    row.ai_suggestion_json = suggestion[:50000] or None
                elif suggestion is None:
                    row.ai_suggestion_json = None
                else:
                    row.ai_suggestion_json = json.dumps(suggestion, ensure_ascii=False)[:50000]
                row.suggested_at = datetime.now() if row.ai_suggestion_json else None
            if "collaboration_tier" in data:
                tier = str(data.get("collaboration_tier") or "").strip() or None
                if tier and tier not in {"auto", "semi_auto", "human_ai"}:
                    raise ValueError("无效协作层级")
                row.collaboration_tier = tier
            row.preview_key = None
            row.previewed_at = None
            row.updated_by = actor_name
            session.flush()
            return self._work_item_dict(source, row)

    @staticmethod
    def _auto_reply_text(type_name: str, reason: str) -> str:
        """按售后子类型生成给买家的标准话术（可自动处理的小额常规单）。"""
        text = f"{type_name} {reason}"
        if "退货退款" in text:
            return "亲，已收到您的退货退款申请～请按页面提示寄回商品，我们收到货核实后会尽快为您办理退款，请您放心～"
        if "退款" in text:
            return "亲，已收到您的退款申请～我们正在为您核实，会尽快为您处理，款项将原路退回，请您留意～"
        return "亲，已收到您的反馈～我们会尽快为您核实处理，请您稍候～"

    def auto_prepare_eligible(self, shop_id: str, *, actor: str = "auto-triage") -> Dict[str, Any]:
        """自动分诊备稿：把本店「AI 可自动处理」且尚无草稿的售后单备好话术。

        只动内部草稿与流程状态（推进到 draft_ready），绝不触碰平台写操作；
        涉及钱的「同意退款」仍由人工在拼多多后台最后确认。
        """
        try:
            from config import get_config
        except Exception:  # pragma: no cover
            return {"prepared": 0, "items": []}
        if not bool(get_config("auto_triage.enabled", True)):
            return {"prepared": 0, "items": []}
        prepared: List[Dict[str, Any]] = []
        for item in self.list_workbench(shop_id=shop_id, resource_type="after_sales", limit=500):
            if not item.get("auto_eligible"):
                continue
            if (item.get("draft_text") or "").strip():
                continue
            if str(item.get("workflow_status") or "new") not in {"new", "collecting_evidence"}:
                continue
            type_name = str(item.get("type_name") or "")
            reason = str(item.get("reason") or "")
            reply_text = self._auto_reply_text(type_name, reason)
            amount = item.get("refund_amount")
            amount_label = f"¥{int(amount) / 100:.2f}" if amount is not None else "—"
            try:
                self.save_work_item(
                    shop_id, "after_sales", item["external_id"],
                    {
                        "workflow_status": "draft_ready",
                        "draft_text": reply_text,
                        "next_action": "话术已备好，核对后在拼多多后台同意退款",
                        "internal_note": f"AI 自动分诊：小额常规售后（{amount_label}），已备好买家话术，待人工确认退款。",
                        "collaboration_tier": "semi_auto",
                        "ai_suggestion": {
                            "category": "常规售后",
                            "risk_level": "low",
                            "collaboration_tier": "semi_auto",
                            "auto_eligible": True,
                            "triage_note": item.get("triage_note"),
                            "reply_text": reply_text,
                            "next_action": "话术已备好，核对后在拼多多后台同意退款",
                            "generated_by": "auto_triage",
                            "auto_executable": False,
                            "requires_human_confirmation": True,
                        },
                    },
                    actor=actor,
                )
                prepared.append({"external_id": item["external_id"], "amount": amount_label})
            except Exception:
                continue
        return {"prepared": len(prepared), "items": prepared}


    # Internal triage stages only — never bulk confirm/result/platform handoff.
    BATCH_TRIAGE_STATUSES = {"new", "collecting_evidence", "draft_ready", "ignored"}

    def batch_triage_work_items(
        self,
        items: List[Dict[str, Any]],
        *,
        patch: Dict[str, Any],
        actor: str = "local-operator",
    ) -> Dict[str, Any]:
        """Batch-update internal triage fields only (assignee/priority/stage/note).

        Never confirms official handoff, never records platform results, never
        mutates Pinduoduo. Soft-fails per item so one bad row does not abort the rest.
        """
        if not items:
            raise ValueError("请至少选择一条处理事项")
        if len(items) > 50:
            raise ValueError("单次批量分诊最多 50 条")

        allowed_keys = {"assignee", "priority_override", "workflow_status", "append_internal_note"}
        unknown = set(patch.keys()) - allowed_keys
        if unknown:
            raise ValueError(f"不支持的批量字段: {', '.join(sorted(unknown))}")
        if not patch:
            raise ValueError("请至少指定一项批量修改（负责人 / 优先级 / 阶段 / 备注）")

        working = dict(patch)

        if "workflow_status" in working and working.get("workflow_status") is not None:
            status = str(working.get("workflow_status") or "").strip()
            if status not in self.BATCH_TRIAGE_STATUSES:
                raise ValueError("批量分诊仅支持：待处理 / 收集举证 / 草稿待复核 / 已忽略")
            working["workflow_status"] = status

        if "priority_override" in working and working.get("priority_override") not in (None, ""):
            level = str(working.get("priority_override") or "").strip()
            if level not in self.PRIORITY_LEVELS:
                raise ValueError("无效的优先级")
            working["priority_override"] = level
        elif "priority_override" in working:
            working["priority_override"] = None

        if "assignee" in working:
            working["assignee"] = str(working.get("assignee") or "").strip()[:120] or None

        note_append = None
        if "append_internal_note" in working:
            note_append = str(working.get("append_internal_note") or "").strip()[:2000] or None
            if not note_append:
                working.pop("append_internal_note", None)
            else:
                working["append_internal_note"] = note_append

        if not working:
            raise ValueError("请至少指定一项有效的批量修改")

        actor_name = str(actor or "local-operator")[:80]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        results: List[Dict[str, Any]] = []
        updated = 0
        failed = 0

        for raw in items:
            shop_id = str((raw or {}).get("shop_id") or "").strip()
            resource_type = str((raw or {}).get("resource_type") or "").strip()
            external_id = str((raw or {}).get("external_id") or "").strip()
            ref = {
                "shop_id": shop_id,
                "resource_type": resource_type,
                "external_id": external_id,
            }
            if not shop_id or not resource_type or not external_id:
                failed += 1
                results.append({**ref, "ok": False, "error": "缺少 shop_id / resource_type / external_id"})
                continue
            if resource_type not in self.RESOURCE_TYPES:
                failed += 1
                results.append({**ref, "ok": False, "error": "未知处理资源类型"})
                continue
            try:
                current = self.get_work_item(shop_id, resource_type, external_id)
                if current is None:
                    raise ValueError("对应的售后、工单、申诉或复议记录不存在")

                data = {
                    "workflow_status": current.get("workflow_status") or "new",
                    "priority_override": current.get("priority_override"),
                    "assignee": current.get("assignee"),
                    "next_action": current.get("next_action"),
                    "draft_text": current.get("draft_text"),
                    "internal_note": current.get("internal_note"),
                    "evidence_checklist": current.get("evidence_checklist") or [],
                }
                if current.get("ai_suggestion") is not None:
                    data["ai_suggestion"] = current.get("ai_suggestion")
                if current.get("collaboration_tier") is not None:
                    data["collaboration_tier"] = current.get("collaboration_tier")

                changed_fields: List[str] = []
                if "workflow_status" in working:
                    data["workflow_status"] = working["workflow_status"]
                    changed_fields.append("workflow_status")
                if "priority_override" in working:
                    data["priority_override"] = working["priority_override"]
                    changed_fields.append("priority_override")
                if "assignee" in working:
                    data["assignee"] = working["assignee"]
                    changed_fields.append("assignee")
                if note_append:
                    bits = []
                    if data.get("internal_note"):
                        bits.append(str(data.get("internal_note")))
                    bits.append(f"[批量分诊] {stamp} {actor_name}：{note_append}")
                    data["internal_note"] = "\n".join(bits)[:12000]
                    changed_fields.append("internal_note")

                saved = self.save_work_item(
                    shop_id, resource_type, external_id, data, actor=actor_name,
                )
                updated += 1
                results.append({
                    **ref,
                    "ok": True,
                    "changed_fields": changed_fields,
                    "workflow_status": saved.get("workflow_status"),
                    "assignee": saved.get("assignee"),
                    "priority_override": saved.get("priority_override"),
                    "priority": saved.get("priority"),
                })
            except ValueError as exc:
                failed += 1
                results.append({**ref, "ok": False, "error": str(exc)})
            except Exception:
                failed += 1
                results.append({**ref, "ok": False, "error": "批量更新失败"})

        patch_fields = sorted(
            k for k in working.keys()
            if k != "append_internal_note" or note_append
        )
        return {
            "total": len(items),
            "updated": updated,
            "failed": failed,
            "patch_fields": patch_fields,
            "platform_mutated": False,
            "can_submit": False,
            "results": results,
        }

    def preview_work_item(
        self, shop_id: str, resource_type: str, external_id: str,
        *, action_type: str = "official_review", actor: str = "local-operator",
    ) -> Dict[str, Any]:
        item = self.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        if item.get("id") is None:
            raise ValueError("请先保存处理草稿，再生成操作预览")
        blockers: List[str] = []
        if not str(item.get("draft_text") or "").strip():
            blockers.append("尚未填写处理/申诉草稿")
        evidence = item.get("evidence_checklist") or []
        if any(not bool(entry.get("checked")) for entry in evidence):
            blockers.append("举证清单仍有未完成项")
        material = json.dumps({
            "shop_id": str(shop_id), "resource_type": resource_type,
            "external_id": str(external_id), "action_type": action_type,
            "draft_text": item.get("draft_text"), "evidence_checklist": evidence,
            "workflow_status": item.get("workflow_status"),
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        preview_key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        now = datetime.now()
        with db_manager.session_scope() as session:
            row = session.query(CommerceWorkItem).filter(CommerceWorkItem.id == item["id"]).first()
            if row:
                row.preview_key = preview_key
                row.previewed_at = now
                row.updated_by = str(actor or "local-operator")[:80]
        return {
            "preview_key": preview_key,
            "idempotency_key": preview_key,
            "resource_type": resource_type,
            "external_id": str(external_id),
            "action_type": str(action_type),
            "official_url": f"https://mms.pinduoduo.com{self.OFFICIAL_ROUTES[resource_type]}",
            "blocking_reasons": blockers,
            "can_handoff": not blockers,
            "can_submit": False,
            "previewed_at": now.isoformat(),
            "safety": {
                "mode": "official_handoff",
                "production_mutation_enabled": False,
                "explicit_second_confirmation_required": True,
                "reason": "真实退款、举证、工单回复、申诉和复议写接口尚未完成端点校验与幂等验收",
            },
        }

    def confirm_official_handoff(
        self,
        shop_id: str,
        resource_type: str,
        external_id: str,
        *,
        preview_key: str,
        actor: str = "local-operator",
    ) -> Dict[str, Any]:
        """Operator confirms semi-auto handoff after safe preview.

        Advances internal workflow only. Never mutates Pinduoduo production state.
        """
        item = self.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        if item.get("id") is None:
            raise ValueError("请先保存处理草稿，再确认交接")
        expected = str(item.get("preview_key") or "").strip()
        provided = str(preview_key or "").strip()
        if not expected:
            raise ValueError("请先完成安全预览，再确认半自动交接")
        if not provided or provided != expected:
            raise ValueError("预览键不匹配或已失效，请重新生成安全预览")
        blockers: List[str] = []
        if not str(item.get("draft_text") or "").strip():
            blockers.append("尚未填写处理/申诉草稿")
        evidence = item.get("evidence_checklist") or []
        if any(not bool(entry.get("checked")) for entry in evidence):
            blockers.append("举证清单仍有未完成项")
        if blockers:
            raise ValueError("；".join(blockers))

        # Re-hash current material so stale previews cannot confirm after edits.
        material = json.dumps({
            "shop_id": str(shop_id), "resource_type": resource_type,
            "external_id": str(external_id), "action_type": "official_review",
            "draft_text": item.get("draft_text"), "evidence_checklist": evidence,
            "workflow_status": item.get("workflow_status"),
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        current_key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        if current_key != expected:
            raise ValueError("草稿或举证已变更，请重新安全预览后再确认")

        note_bits = []
        if item.get("internal_note"):
            note_bits.append(str(item.get("internal_note")))
        note_bits.append(
            f"[半自动确认] {actor} 已确认内部草稿并交接官方后台（preview={expected[:12]}…）；系统未自动提交平台写操作。"
        )
        saved = self.save_work_item(
            shop_id,
            resource_type,
            external_id,
            {
                "workflow_status": "awaiting_official",
                "priority_override": item.get("priority_override"),
                "assignee": item.get("assignee"),
                "next_action": "已确认交接：请在官方后台人工提交，并回填结果",
                "draft_text": item.get("draft_text"),
                "internal_note": "\n".join(note_bits)[:12000],
                "evidence_checklist": evidence,
                "collaboration_tier": item.get("collaboration_tier") or "semi_auto",
                "ai_suggestion": item.get("ai_suggestion"),
            },
            actor=actor,
        )
        # Preserve last confirmed preview marker for audit trail.
        with db_manager.session_scope() as session:
            row = session.query(CommerceWorkItem).filter(CommerceWorkItem.id == saved["id"]).first()
            if row:
                row.preview_key = expected
                row.previewed_at = datetime.now()
                row.updated_by = str(actor or "local-operator")[:80]
                session.flush()
                source = self._load_source(shop_id, resource_type, external_id)
                saved = self._work_item_dict(source, row) if source else saved
        return {
            "item": saved,
            "preview_key": expected,
            "official_url": f"https://mms.pinduoduo.com{self.OFFICIAL_ROUTES[resource_type]}",
            "workflow_status": "awaiting_official",
            "can_submit": False,
            "platform_mutated": False,
            "safety": {
                "mode": "official_handoff_confirmed",
                "production_mutation_enabled": False,
                "explicit_second_confirmation_required": True,
                "reason": "仅确认内部半自动交接；平台提交必须在官方页由人工完成",
            },
        }


    def record_work_item_result(
        self,
        shop_id: str,
        resource_type: str,
        external_id: str,
        *,
        workflow_status: str,
        result_note: Optional[str] = None,
        actor: str = "local-operator",
    ) -> Dict[str, Any]:
        """Record official-handling outcome inside the system after human platform work.

        This closes the in-system loop (awaiting_official → submitted/closed/ignored)
        without calling or mutating any Pinduoduo write API.
        """
        status = str(workflow_status or "").strip()
        if status not in self.RESULT_STATUSES:
            raise ValueError("结果状态仅支持：已在官方提交 / 已关闭 / 已忽略")
        item = self.get_work_item(shop_id, resource_type, external_id)
        if item is None:
            raise ValueError("处理记录不存在")
        if item.get("id") is None:
            raise ValueError("请先保存处理草稿，再回填官方结果")

        note = str(result_note or "").strip()[:12000] or None
        actor_name = str(actor or "local-operator")[:80]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        status_label = {
            "official_submitted": "已在官方提交",
            "closed": "已关闭",
            "ignored": "已忽略",
        }.get(status, status)

        note_bits: List[str] = []
        if item.get("internal_note"):
            note_bits.append(str(item.get("internal_note")))
        result_line = f"[官方结果回填] {stamp} {actor_name} → {status_label}"
        if note:
            result_line += f"：{note}"
        else:
            result_line += "（无补充说明）"
        note_bits.append(result_line)
        next_action = {
            "official_submitted": "已在官方后台提交，等待平台结果或继续跟进",
            "closed": "系统内已关闭；如平台仍有状态请以官方为准",
            "ignored": "系统内已忽略；不再作为处理台待办",
        }[status]

        saved = self.save_work_item(
            shop_id,
            resource_type,
            external_id,
            {
                "workflow_status": status,
                "priority_override": item.get("priority_override"),
                "assignee": item.get("assignee"),
                "next_action": next_action,
                "draft_text": item.get("draft_text"),
                "internal_note": "\n".join(note_bits)[:12000],
                "evidence_checklist": item.get("evidence_checklist") or [],
                "collaboration_tier": item.get("collaboration_tier"),
                "ai_suggestion": item.get("ai_suggestion"),
            },
            actor=actor_name,
        )

        with db_manager.session_scope() as session:
            row = session.query(CommerceWorkItem).filter(CommerceWorkItem.id == saved["id"]).first()
            if row:
                # Preserve last handoff preview marker when present; result is separate.
                if item.get("preview_key"):
                    row.preview_key = item.get("preview_key")
                if item.get("previewed_at"):
                    try:
                        row.previewed_at = datetime.fromisoformat(str(item["previewed_at"]))
                    except (TypeError, ValueError):
                        pass
                row.result_note = note
                row.result_recorded_at = datetime.now()
                row.result_recorded_by = actor_name
                row.updated_by = actor_name
                session.flush()
                source = self._load_source(shop_id, resource_type, external_id)
                saved = self._work_item_dict(source, row) if source else saved

        return {
            "item": saved,
            "workflow_status": status,
            "result_note": note,
            "can_submit": False,
            "platform_mutated": False,
            "safety": {
                "mode": "official_result_backfill",
                "production_mutation_enabled": False,
                "explicit_second_confirmation_required": False,
                "reason": "仅回填系统内处理结果；平台提交仍由人工在官方页完成",
            },
        }

    def _load_source(self, shop_id: str, resource_type: str, external_id: str) -> Optional[Dict[str, Any]]:
        if resource_type not in self.RESOURCE_TYPES:
            raise ValueError("未知处理资源类型")
        with db_manager.session_scope() as session:
            if resource_type == "after_sales":
                row = session.query(AfterSalesCase).filter(AfterSalesCase.shop_raw_id == str(shop_id), AfterSalesCase.external_id == str(external_id)).first()
                return self._work_source(resource_type, self._after_sales_dict(row)) if row else None
            if resource_type == "ticket":
                row = session.query(ServiceTicket).filter(ServiceTicket.shop_raw_id == str(shop_id), ServiceTicket.external_id == str(external_id)).first()
                return self._work_source(resource_type, self._ticket_dict(row)) if row else None
            q = session.query(AppealCase).filter(AppealCase.shop_raw_id == str(shop_id), AppealCase.external_id == str(external_id))
            if resource_type == "reconsideration":
                q = q.filter(or_(AppealCase.reconsideration.is_(True), AppealCase.appeal_kind == "reconsideration"))
            else:
                q = q.filter(AppealCase.reconsideration.is_(False), AppealCase.appeal_kind != "reconsideration")
            row = q.first()
            return self._work_source(resource_type, self._appeal_dict(row)) if row else None

    def _work_source(self, resource_type: str, row: Dict[str, Any]) -> Dict[str, Any]:
        # 原始 title（售后状态文案 / 工单问题标题），避免被商品名覆盖后丢失。
        source_title = row.get("title")
        title = row.get("goods_name") or source_title or row.get("problem_type") or {
            "after_sales": "售后单", "ticket": "平台工单", "appeal": "申诉", "reconsideration": "复议",
        }[resource_type]
        source_status = (
            row.get("status_display")
            or row.get("display_status")
            or row.get("after_sales_status_display")
            or row.get("status")
            or row.get("precheck_result")
            or "未知"
        )
        suggested = {
            "after_sales": "核对退款原因、金额、物流与聊天记录，准备协商或举证草稿",
            "ticket": "核对平台规则与处罚风险，准备工单回复和证据说明",
            "appeal": "完成申诉预检、金额核对和举证草稿，人工复核后转官方后台",
            "reconsideration": "复盘驳回原因并补充新证据，人工复核后转官方后台复议",
        }[resource_type]
        if resource_type == "ticket" and row.get("punished"):
            suggested = "优先核对处罚依据、平台规则和履约证据，准备工单回复"
        if row.get("evidence_required") or any("举证" in str(action) for action in row.get("available_actions") or []):
            suggested = "优先补齐举证清单和处理草稿，截止前转官方后台复核"
        return {
            **row,
            "resource_type": resource_type,
            "title": title,
            "source_title": source_title,
            "source_status": source_status,
            "suggested_action": suggested,
            "official_route": self.OFFICIAL_ROUTES[resource_type],
        }

    def _triage(self, payload: Dict[str, Any]) -> tuple[bool, str]:
        """实时分诊：判断该工作项是否属于 AI 可自动处理的常规单。

        规则（读 config 的 auto_triage 段）：
        - 申诉/复议、带处罚 → 一律需人工
        - 售后：退款金额 ≤ 阈值 且 原因/子类型命中白名单 → 可自动
        - 工单：业务类型命中白名单 → 可自动（白名单为空则默认需人工）
        返回 (auto_eligible, triage_note)，note 为给运营看的中文说明。
        """
        try:
            from config import get_config
        except Exception:  # pragma: no cover
            return False, "需人工处理"
        if not bool(get_config("auto_triage.enabled", True)):
            return False, "自动分诊未启用"
        resource_type = str(payload.get("resource_type") or "")
        if resource_type in {"appeal", "reconsideration"}:
            return False, "申诉/复议需人工处理"
        if payload.get("punished"):
            return False, "涉及处罚，需人工处理"
        if resource_type == "after_sales":
            amount = payload.get("refund_amount")
            try:
                threshold_yuan = float(get_config("auto_triage.refund_threshold_yuan", 50))
            except (TypeError, ValueError):
                threshold_yuan = 50.0
            threshold_cents = int(round(threshold_yuan * 100))
            if amount is None:
                return False, "退款金额未知，需人工确认"
            if int(amount) > threshold_cents:
                return False, f"退款 ¥{int(amount) / 100:.2f} 超过阈值 ¥{threshold_yuan:g}，需人工"
            reasons = get_config("auto_triage.after_sales_reasons", None)
            if reasons is None:
                reasons = DEFAULT_AUTO_TRIAGE_REASONS
            reason = str(payload.get("reason") or "")
            type_name = str(payload.get("type_name") or "")
            haystack = f"{reason} {type_name}"
            if not any(str(w) for w in reasons if str(w) and str(w) in haystack):
                return False, f"售后原因「{reason or type_name or '未标注'}」不在自动处理白名单"
            return True, f"小额常规售后（¥{int(amount) / 100:.2f}），AI 已备好处理方案"
        if resource_type == "ticket":
            ticket_types = get_config("auto_triage.ticket_types", None) or []
            biz = str(payload.get("business_type_display") or payload.get("reason") or "")
            if not ticket_types:
                return False, "工单默认需人工（可在设置中配置自动处理白名单）"
            if not any(str(w) for w in ticket_types if str(w) and str(w) in biz):
                return False, f"工单类型「{biz or '未标注'}」不在自动处理白名单"
            return True, "常规工单，AI 已备好处理方案"
        return False, "需人工处理"

    def _work_item_dict(self, source: Dict[str, Any], row: Optional[CommerceWorkItem]) -> Dict[str, Any]:
        evidence = _json_list(row.evidence_checklist) if row else self._normalize_evidence(None, source["resource_type"])
        override = row.priority_override if row else None
        priority, score = self._priority(source, override)
        payload = {
            "id": row.id if row else None,
            "shop_id": source["shop_id"],
            "resource_type": source["resource_type"],
            "external_id": source["external_id"],
            "order_id": source.get("order_id"),
            "title": source.get("title"),
            "source_title": source.get("source_title"),
            "reason": source.get("reason") or source.get("problem_type") or source.get("after_sales_type"),
            "reason_code": source.get("reason_code"),
            "source_status": source.get("source_status"),
            "deadline_at": source.get("deadline_at"),
            # 售后子类型与金额（分）
            "case_type": source.get("case_type"),
            "type_name": source.get("type_name"),
            "refund_amount": source.get("refund_amount"),
            "coupon_amount": source.get("coupon_amount"),
            "order_amount": source.get("order_amount"),
            # 商品信息
            "goods_name": source.get("goods_name"),
            "goods_spec": source.get("goods_spec"),
            "thumb_url": source.get("thumb_url"),
            # 工单业务类型 / 状态展示
            "business_type_display": source.get("business_type_display"),
            "display_status": source.get("display_status"),
            "status_display": source.get("status_display"),
            "service_domain_display": source.get("service_domain_display"),
            "synced_at": source.get("synced_at"),
            "evidence_required": bool(source.get("evidence_required")) or any("举证" in str(x) for x in source.get("available_actions") or []),
            "punished": bool(source.get("punished")),
            "temporarily_unavailable": bool(source.get("temporarily_unavailable")),
            "priority": priority,
            "priority_score": score,
            "priority_override": override,
            "workflow_status": row.workflow_status if row else "new",
            "assignee": row.assignee if row else None,
            "next_action": (row.next_action if row and row.next_action else source.get("suggested_action")),
            "suggested_action": source.get("suggested_action"),
            "draft_text": row.draft_text if row else None,
            "internal_note": row.internal_note if row else None,
            "ai_suggestion": _json_obj(row.ai_suggestion_json) if row and getattr(row, "ai_suggestion_json", None) else None,
            "collaboration_tier": (row.collaboration_tier if row and getattr(row, "collaboration_tier", None) else None),
            "suggested_at": _iso(row.suggested_at) if row and getattr(row, "suggested_at", None) else None,
            "evidence_checklist": evidence,
            "evidence_completed": sum(1 for entry in evidence if entry.get("checked")),
            "evidence_total": len(evidence),
            "preview_key": row.preview_key if row else None,
            "previewed_at": _iso(row.previewed_at) if row else None,
            "result_note": row.result_note if row and getattr(row, "result_note", None) else None,
            "result_recorded_at": _iso(row.result_recorded_at) if row and getattr(row, "result_recorded_at", None) else None,
            "result_recorded_by": row.result_recorded_by if row and getattr(row, "result_recorded_by", None) else None,
            "official_route": source.get("official_route"),
            "updated_at": _iso(row.updated_at) if row else source.get("updated_at"),
        }
        suggestion = payload.get("ai_suggestion") if isinstance(payload.get("ai_suggestion"), dict) else {}
        plan = suggestion.get("execution_plan") if isinstance(suggestion.get("execution_plan"), dict) else None
        if plan:
            payload["execution_plan"] = plan
        auto_eligible, triage_note = self._triage(payload)
        payload["auto_eligible"] = auto_eligible
        payload["triage_note"] = triage_note
        return payload

    def _priority(self, source: Dict[str, Any], override: Optional[str] = None) -> tuple[str, int]:
        score = 0
        deadline = source.get("deadline_at")
        if deadline:
            try:
                due = datetime.fromisoformat(str(deadline))
                seconds = (due - datetime.now()).total_seconds()
                if seconds <= 0:
                    score += 100
                elif seconds <= 6 * 3600:
                    score += 75
                elif seconds <= 24 * 3600:
                    score += 55
                elif seconds <= 72 * 3600:
                    score += 25
            except (TypeError, ValueError):
                pass
        if source.get("punished"):
            score += 45
        if source.get("evidence_required") or any("举证" in str(x) for x in source.get("available_actions") or []):
            score += 35
        if source.get("temporarily_unavailable"):
            score += 10
        calculated = "urgent" if score >= 100 else "high" if score >= 60 else "medium" if score >= 25 else "normal"
        if override:
            ordering = {"urgent": 140, "high": 90, "medium": 50, "normal": 10, "low": 0}
            return override, max(score, ordering[override])
        return calculated, score

    def _normalize_evidence(self, value: Any, resource_type: str) -> List[Dict[str, Any]]:
        if value is None:
            value = [{"label": label, "checked": False} for label in self.DEFAULT_EVIDENCE[resource_type]]
        if not isinstance(value, list):
            raise ValueError("举证清单必须是数组")
        result: List[Dict[str, Any]] = []
        for entry in value[:20]:
            if isinstance(entry, str):
                label, checked = entry, False
            elif isinstance(entry, dict):
                label, checked = entry.get("label"), bool(entry.get("checked"))
            else:
                continue
            label = str(label or "").strip()[:200]
            if label:
                result.append({"label": label, "checked": checked})
        if not result:
            result = [{"label": label, "checked": False} for label in self.DEFAULT_EVIDENCE[resource_type]]
        return result

    @staticmethod
    def _base(row: Any) -> Dict[str, Any]:
        return {"id": row.id, "shop_id": row.shop_raw_id, "external_id": row.external_id, "synced_at": _iso(row.synced_at), "updated_at": _iso(row.updated_at)}

    def _order_dict(self, row: OrderRecord) -> Dict[str, Any]:
        return {
            **self._base(row),
            "status": row.status,
            "status_name": row.status_name,
            "status_display": _display_status(row.status_name, row.status, "订单状态"),
            "shipping_status": row.shipping_status,
            "shipping_status_name": row.shipping_status_name,
            "shipping_status_display": _display_status(
                row.shipping_status_name, row.shipping_status, "物流状态"
            ),
            "delivery_status": row.delivery_status,
            "delivery_status_name": row.delivery_status_name,
            "delivery_status_display": _display_status(
                row.delivery_status_name, row.delivery_status, "配送状态"
            ),
            "fulfillment_status": row.fulfillment_status,
            "fulfillment_status_name": row.fulfillment_status_name,
            "fulfillment_status_display": _display_status(
                row.fulfillment_status_name, row.fulfillment_status, "履约状态"
            ),
            "risk_status": row.risk_status,
            "risk_status_name": row.risk_status_name,
            "risk_status_display": _display_status(row.risk_status_name, row.risk_status, "风险状态"),
            "group_status": row.group_status,
            "group_status_name": row.group_status_name,
            "group_status_display": _display_status(row.group_status_name, row.group_status, "拼单状态"),
            "goods_id": row.goods_id,
            "goods_name": row.goods_name,
            "goods_spec": row.goods_spec,
            "goods_quantity": row.goods_quantity,
            "goods_amount": row.goods_amount,
            "shipping_amount": row.shipping_amount,
            "buyer_alias": row.buyer_alias,
            "province": row.province,
            "tracking_number": row.tracking_number,
            "outer_goods_id": row.outer_goods_id,
            "outer_sku_id": row.outer_sku_id,
            "ordered_at": _iso(row.ordered_at),
            "source_created_at": _iso(row.created_at_source),
        }

    def _after_sales_dict(self, row: AfterSalesCase) -> Dict[str, Any]:
        actions = _json_list(row.available_actions)
        return {**self._base(row), "order_id": row.order_external_id, "ticket_id": row.ticket_external_id, "case_type": row.case_type, "type_name": row.type_name, "status": row.status, "status_name": row.status_name, "status_display": _display_status(row.status_name, row.status, "售后状态"), "title": row.title, "reason_code": row.reason_code, "reason": row.reason, "refund_amount": row.refund_amount, "coupon_amount": row.coupon_amount, "order_amount": row.order_amount, "received_amount": row.received_amount, "goods_name": row.goods_name, "goods_spec": row.goods_spec, "goods_quantity": row.goods_quantity, "thumb_url": row.thumb_url, "merchant_shipping_status": row.merchant_shipping_status, "reverse_tracking_number": row.reverse_tracking_number, "remaining_seconds": row.remaining_seconds, "deadline_at": _iso(row.deadline_at), "deadline_action": row.deadline_action, "available_actions": actions, "merchant_remark": row.merchant_remark, "merchant_remark_tag": row.merchant_remark_tag, "opened_at": _iso(row.opened_at), "closed_at": _iso(row.closed_at)}

    def _ticket_dict(self, row: ServiceTicket) -> Dict[str, Any]:
        return {**self._base(row), "order_id": row.order_external_id, "business_type": row.business_type, "business_type_name": row.business_type_name, "business_type_display": _display_status(row.business_type_name, row.business_type, "业务类型"), "problem_type": row.problem_type, "title": row.title, "status": row.status, "display_status": row.display_status, "status_display": _display_status(row.display_status, row.status, "工单状态"), "service_domain": row.service_domain, "service_domain_name": row.service_domain_name, "service_domain_display": _display_status(row.service_domain_name, row.service_domain, "业务域"), "goods_name": row.goods_name, "thumb_url": row.thumb_url, "punished": row.punished, "deadline_at": _iso(row.deadline_at), "hide_countdown": row.hide_countdown, "opened_at": _iso(row.opened_at)}

    def _appeal_dict(self, row: AppealCase) -> Dict[str, Any]:
        after_sales_status_display = _display_status(
            row.after_sales_status_name, row.after_sales_status, "售后状态"
        )
        status_display = (
            after_sales_status_display
            if after_sales_status_display != "未知"
            else (row.precheck_result or "未知")
        )
        return {**self._base(row), "appeal_kind": row.appeal_kind, "order_id": row.order_external_id, "after_sales_id": row.after_sales_external_id, "ticket_id": row.ticket_external_id, "after_sales_type": row.after_sales_type, "after_sales_status": row.after_sales_status, "after_sales_status_name": row.after_sales_status_name, "after_sales_status_display": after_sales_status_display, "status_display": status_display, "reason_code": row.reason_code, "reason": row.reason, "goods_name": row.goods_name, "goods_spec": row.goods_spec, "thumb_url": row.thumb_url, "refund_amount": row.refund_amount, "received_amount": row.received_amount, "cargo_appeal_amount": row.cargo_appeal_amount, "freight_appeal_amount": row.freight_appeal_amount, "remaining_seconds": row.remaining_seconds, "deadline_at": _iso(row.deadline_at), "precheck_result": row.precheck_result, "hidden": row.hidden, "temporarily_unavailable": row.temporarily_unavailable, "low_pass_rate": row.low_pass_rate, "reconsideration": row.reconsideration, "evidence_required": row.evidence_required, "refunded_at": _iso(row.refunded_at)}


commerce_service = CommerceService()
