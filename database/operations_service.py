"""运营数据服务：消息审计、KPI、趋势、告警、DSR 与日报。"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func

from database import db_manager
from database.models import (
    DailyReport,
    DsrSnapshot,
    MessageRecord,
    OperationalAlert,
    Shop,
)
from utils.logger_loguru import get_logger

logger = get_logger("OperationsService")


class OperationsService:
    """所有运营指标的唯一数据入口；禁止 UI 自己拼假数据。"""

    def record_inbound(self, context) -> Optional[int]:
        """收到用户消息时落库；同店铺+来源消息ID去重。"""
        try:
            kw = getattr(context, "kwargs", None)
            shop_id = str(getattr(kw, "shop_id", "") or "")
            source_id = str(getattr(kw, "msg_id", "") or "")
            if not shop_id:
                return None
            with db_manager.session_scope() as session:
                if source_id:
                    existed = session.query(MessageRecord).filter(
                        MessageRecord.shop_raw_id == shop_id,
                        MessageRecord.source_message_id == source_id,
                    ).first()
                    if existed:
                        return existed.id
                raw = getattr(kw, "raw_data", None)
                row = MessageRecord(
                    shop_raw_id=shop_id,
                    account_user_id=str(getattr(kw, "user_id", "") or ""),
                    account_username=str(getattr(kw, "username", "") or ""),
                    source_message_id=source_id or None,
                    conversation_id=str(getattr(kw, "from_uid", "") or ""),
                    buyer_uid=str(getattr(kw, "from_uid", "") or ""),
                    buyer_nickname=str(getattr(kw, "nickname", "") or ""),
                    message_type=str(getattr(context, "type", "text")),
                    inbound_content=str(getattr(context, "content", "") or "")[:10000],
                    raw_data=json.dumps(raw, ensure_ascii=False, default=str) if raw else None,
                    status="received",
                    received_at=datetime.now(),
                )
                session.add(row)
                session.flush()
                return row.id
        except Exception as e:
            logger.error(f"记录入站消息失败: {e}")
            return None

    def mark_result(
        self,
        context,
        *,
        handler: str,
        status: str,
        success: bool,
        outbound_content: Optional[str] = None,
        transferred: bool = False,
        error_message: Optional[str] = None,
    ) -> bool:
        """更新最近的对应消息处理结果。"""
        try:
            kw = getattr(context, "kwargs", None)
            shop_id = str(getattr(kw, "shop_id", "") or "")
            source_id = str(getattr(kw, "msg_id", "") or "")
            buyer_uid = str(getattr(kw, "from_uid", "") or "")
            with db_manager.session_scope() as session:
                q = session.query(MessageRecord).filter(MessageRecord.shop_raw_id == shop_id)
                if source_id:
                    q = q.filter(MessageRecord.source_message_id == source_id)
                elif buyer_uid:
                    q = q.filter(MessageRecord.buyer_uid == buyer_uid)
                row = q.order_by(MessageRecord.received_at.desc()).first()
                if not row:
                    record_id = self.record_inbound(context)
                    if record_id:
                        row = session.get(MessageRecord, record_id)
                if not row:
                    return False
                now = datetime.now()
                row.handler = handler
                row.status = status
                row.success = success
                row.transferred = transferred
                row.outbound_content = (outbound_content or "")[:10000] or None
                row.error_message = (error_message or "")[:3000] or None
                if status in {"replied", "transferred", "failed"}:
                    row.replied_at = now
                    if row.received_at:
                        row.response_time_ms = max(0, int((now - row.received_at).total_seconds() * 1000))
                return True
        except Exception as e:
            logger.error(f"更新消息处理结果失败: {e}")
            return False

    def create_alert(
        self,
        alert_type: str,
        title: str,
        detail: str = "",
        *,
        shop_id: Optional[str] = None,
        severity: str = "warning",
    ) -> Optional[int]:
        try:
            with db_manager.session_scope() as session:
                # 同店铺同类型未解决告警 30 分钟内合并，避免断线重连刷屏
                since = datetime.now() - timedelta(minutes=30)
                existing = session.query(OperationalAlert).filter(
                    OperationalAlert.alert_type == alert_type,
                    OperationalAlert.title == title,
                    OperationalAlert.resolved == False,
                    OperationalAlert.created_at >= since,
                )
                if shop_id:
                    existing = existing.filter(OperationalAlert.shop_raw_id == str(shop_id))
                hit = existing.first()
                if hit:
                    hit.detail = detail[:5000]
                    hit.severity = severity
                    hit.created_at = datetime.now()
                    return int(hit.id)
                row = OperationalAlert(
                    shop_raw_id=str(shop_id) if shop_id else None,
                    alert_type=alert_type,
                    severity=severity,
                    title=title,
                    detail=detail[:5000],
                )
                session.add(row)
                session.flush()
                return row.id
        except Exception as e:
            logger.error(f"创建告警失败: {e}")
            return None

    def resolve_alert(self, alert_id: int) -> bool:
        try:
            with db_manager.session_scope() as session:
                row = session.get(OperationalAlert, alert_id)
                if not row:
                    return False
                row.resolved = True
                row.resolved_at = datetime.now()
                return True
        except Exception:
            return False

    def resolve_alerts_by_type(
        self,
        alert_type: str,
        *,
        shop_id: Optional[str] = None,
        title_contains: Optional[str] = None,
    ) -> int:
        """Resolve open alerts of a type (optionally filtered by shop/title substring)."""
        try:
            with db_manager.session_scope() as session:
                q = session.query(OperationalAlert).filter(
                    OperationalAlert.alert_type == alert_type,
                    OperationalAlert.resolved == False,
                )
                if shop_id:
                    q = q.filter(OperationalAlert.shop_raw_id == str(shop_id))
                if title_contains:
                    q = q.filter(OperationalAlert.title.contains(title_contains))
                rows = q.all()
                now = datetime.now()
                for row in rows:
                    row.resolved = True
                    row.resolved_at = now
                return len(rows)
        except Exception as e:
            logger.error(f"批量解决告警失败: {e}")
            return 0

    def _start_at(self, days: int) -> datetime:
        return datetime.now() - timedelta(days=max(1, days))

    def summary(self, days: int = 7, shop_id: Optional[str] = None, shop_ids: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        """返回真实运营 KPI。"""
        start = self._start_at(days)
        with db_manager.session_scope() as session:
            q = session.query(MessageRecord).filter(MessageRecord.received_at >= start)
            if shop_ids is not None:
                q = q.filter(MessageRecord.shop_raw_id.in_({str(x) for x in shop_ids}))
            elif shop_id and shop_id != "all":
                q = q.filter(MessageRecord.shop_raw_id == str(shop_id))
            rows = q.all()

            inbound = len(rows)
            replied = sum(1 for r in rows if r.status == "replied" and r.success)
            transferred = sum(1 for r in rows if r.transferred or r.status == "transferred")
            failed = sum(1 for r in rows if r.status == "failed" or r.success is False)
            response_values = [r.response_time_ms for r in rows if r.response_time_ms is not None and r.success]
            within_3m = sum(1 for v in response_values if v <= 180000)
            avg_ms = int(sum(response_values) / len(response_values)) if response_values else None
            reply_rate = round(replied / inbound * 100, 1) if inbound else None
            three_min_rate = round(within_3m / len(response_values) * 100, 1) if response_values else None
            transfer_rate = round(transferred / inbound * 100, 1) if inbound else None
            failure_rate = round(failed / inbound * 100, 1) if inbound else None

            alerts_q = session.query(OperationalAlert).filter(OperationalAlert.resolved == False)
            if shop_ids is not None:
                alerts_q = alerts_q.filter(OperationalAlert.shop_raw_id.in_({str(x) for x in shop_ids}))
            elif shop_id and shop_id != "all":
                alerts_q = alerts_q.filter(OperationalAlert.shop_raw_id == str(shop_id))

            return {
                "days": days,
                "inbound": inbound,
                "replied": replied,
                "reply_rate": reply_rate,
                "three_min_rate": three_min_rate,
                "avg_response_ms": avg_ms,
                "transferred": transferred,
                "transfer_rate": transfer_rate,
                "failed": failed,
                "failure_rate": failure_rate,
                "open_alerts": alerts_q.count(),
            }

    def trend(self, days: int = 7, shop_id: Optional[str] = None, shop_ids: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        start_day = date.today() - timedelta(days=max(1, days) - 1)
        result = {
            (start_day + timedelta(days=i)).isoformat(): {"date": (start_day + timedelta(days=i)).isoformat(), "inbound": 0, "replied": 0, "transferred": 0, "failed": 0}
            for i in range(days)
        }
        with db_manager.session_scope() as session:
            q = session.query(MessageRecord).filter(MessageRecord.received_at >= datetime.combine(start_day, datetime.min.time()))
            if shop_ids is not None:
                q = q.filter(MessageRecord.shop_raw_id.in_({str(x) for x in shop_ids}))
            elif shop_id and shop_id != "all":
                q = q.filter(MessageRecord.shop_raw_id == str(shop_id))
            for row in q.all():
                key = row.received_at.date().isoformat()
                if key not in result:
                    continue
                result[key]["inbound"] += 1
                if row.status == "replied" and row.success:
                    result[key]["replied"] += 1
                if row.transferred or row.status == "transferred":
                    result[key]["transferred"] += 1
                if row.status == "failed" or row.success is False:
                    result[key]["failed"] += 1
        return list(result.values())

    def per_shop(self, days: int = 7, shop_ids: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        start = self._start_at(days)
        with db_manager.session_scope() as session:
            shop_query = session.query(Shop)
            message_query = session.query(MessageRecord).filter(MessageRecord.received_at >= start)
            if shop_ids is not None:
                allowed = {str(x) for x in shop_ids}
                shop_query = shop_query.filter(Shop.shop_id.in_(allowed))
                message_query = message_query.filter(MessageRecord.shop_raw_id.in_(allowed))
            shops = shop_query.all()
            rows = message_query.all()
            grouped: Dict[str, List[MessageRecord]] = defaultdict(list)
            for row in rows:
                grouped[row.shop_raw_id].append(row)
            output = []
            for shop in shops:
                items = grouped.get(str(shop.shop_id), [])
                response_values = [r.response_time_ms for r in items if r.response_time_ms is not None and r.success]
                replied = sum(1 for r in items if r.status == "replied" and r.success)
                transfer = sum(1 for r in items if r.transferred)
                output.append({
                    "shop_id": str(shop.shop_id),
                    "shop_name": shop.shop_name,
                    "messages": len(items),
                    "reply_rate": round(replied / len(items) * 100, 1) if items else None,
                    "three_min_rate": round(sum(v <= 180000 for v in response_values) / len(response_values) * 100, 1) if response_values else None,
                    "avg_response_ms": int(sum(response_values) / len(response_values)) if response_values else None,
                    "transferred": transfer,
                })
            return output

    def recent_messages(self, limit: int = 50, shop_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            q = session.query(MessageRecord)
            if shop_id and shop_id != "all":
                q = q.filter(MessageRecord.shop_raw_id == str(shop_id))
            rows = q.order_by(MessageRecord.received_at.desc()).limit(limit).all()
            return [{
                "id": r.id,
                "shop_id": r.shop_raw_id,
                "account_user_id": r.account_user_id or "",
                "account_username": r.account_username or "",
                "buyer_uid": r.buyer_uid or "",
                "buyer": r.buyer_nickname or r.buyer_uid or "未知买家",
                "content": r.inbound_content or "",
                "reply": r.outbound_content or "",
                "handler": r.handler or "",
                "status": r.status,
                "success": r.success,
                "error_message": r.error_message or "",
                "response_time_ms": r.response_time_ms,
                "received_at": r.received_at,
            } for r in rows]

    @staticmethod
    def _serialize_message(r: MessageRecord) -> Dict[str, Any]:
        return {
            "id": r.id,
            "shop_id": r.shop_raw_id,
            "account_user_id": r.account_user_id or "",
            "account_username": r.account_username or "",
            "buyer_uid": r.buyer_uid or "",
            "buyer": r.buyer_nickname or r.buyer_uid or "未知买家",
            "message_type": r.message_type or "text",
            "content": r.inbound_content or "",
            "reply": r.outbound_content or "",
            "handler": r.handler or "",
            "status": r.status,
            "success": r.success,
            "transferred": bool(r.transferred),
            "error_message": r.error_message or "",
            "response_time_ms": r.response_time_ms,
            "received_at": r.received_at,
            "replied_at": r.replied_at,
        }

    # 需要人工关注的消息状态：未处理、处理中、AI 失败
    _ATTENTION_STATUSES = {"received", "processing", "failed"}

    def conversation_threads(
        self,
        limit: int = 100,
        shop_id: Optional[str] = None,
        scan_limit: int = 5000,
    ) -> List[Dict[str, Any]]:
        """按（店铺, 买家）聚合本地留存的全部消息为会话线程。

        同一买家历史多次咨询都归并到一个线程，解决“客服接入时看不到
        之前咨询记录”的问题（本地留存范围内）。
        """
        with db_manager.session_scope() as session:
            q = session.query(MessageRecord)
            if shop_id and shop_id != "all":
                q = q.filter(MessageRecord.shop_raw_id == str(shop_id))
            rows = q.order_by(MessageRecord.received_at.desc()).limit(scan_limit).all()
            threads: Dict[tuple, Dict[str, Any]] = {}
            for r in rows:
                buyer_key = r.buyer_uid or r.conversation_id or ""
                if not buyer_key:
                    continue
                key = (r.shop_raw_id, buyer_key)
                t = threads.get(key)
                if t is None:
                    # rows 按时间倒序，首次命中即该线程最新一条
                    t = threads[key] = {
                        "shop_id": r.shop_raw_id,
                        "buyer_uid": buyer_key,
                        "buyer": r.buyer_nickname or buyer_key or "未知买家",
                        "account_user_id": r.account_user_id or "",
                        "account_username": r.account_username or "",
                        "last_message_id": r.id,
                        "last_content": (r.inbound_content or "")[:200],
                        "last_reply": (r.outbound_content or "")[:200],
                        "last_status": r.status,
                        "last_handler": r.handler or "",
                        "last_received_at": r.received_at,
                        "first_received_at": r.received_at,
                        "message_count": 0,
                        "attention_count": 0,
                    }
                t["message_count"] += 1
                if r.status in self._ATTENTION_STATUSES:
                    t["attention_count"] += 1
                if r.received_at and (t["first_received_at"] is None or r.received_at < t["first_received_at"]):
                    t["first_received_at"] = r.received_at
                if not t["buyer"] or t["buyer"] == t["buyer_uid"]:
                    if r.buyer_nickname:
                        t["buyer"] = r.buyer_nickname
            ordered = sorted(
                threads.values(),
                key=lambda x: x["last_received_at"] or datetime.min,
                reverse=True,
            )
            return ordered[:max(1, int(limit))]

    def conversation_messages(
        self,
        shop_id: str,
        buyer_uid: str,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        """单个买家在单店铺的完整本地历史（含此前所有咨询），按时间升序。"""
        with db_manager.session_scope() as session:
            rows = (
                session.query(MessageRecord)
                .filter(
                    MessageRecord.shop_raw_id == str(shop_id),
                    (MessageRecord.buyer_uid == str(buyer_uid))
                    | (MessageRecord.conversation_id == str(buyer_uid)),
                )
                .order_by(MessageRecord.received_at.desc())
                .limit(max(1, int(limit)))
                .all()
            )
            return [self._serialize_message(r) for r in reversed(rows)]

    def buyer_profile(self, shop_id: str, buyer_uid: str) -> Dict[str, Any]:
        """买家画像：完全来自本地真实消息记录，不足的字段返回空。"""
        rows = self.conversation_messages(shop_id, buyer_uid, limit=1000)
        if not rows:
            return {}
        nickname = next((r["buyer"] for r in reversed(rows) if r["buyer"] and r["buyer"] != r["buyer_uid"]), rows[-1]["buyer"])
        today = date.today()
        return {
            "shop_id": str(shop_id),
            "buyer_uid": str(buyer_uid),
            "buyer": nickname,
            "first_contact_at": rows[0]["received_at"],
            "last_contact_at": rows[-1]["received_at"],
            "total_messages": len(rows),
            "today_messages": sum(1 for r in rows if r["received_at"] and r["received_at"].date() == today),
            "ai_replied": sum(1 for r in rows if r["status"] == "replied" and r["handler"] == "ai"),
            "manual_replied": sum(1 for r in rows if r["status"] == "replied" and r["handler"] == "manual"),
            "transferred": sum(1 for r in rows if r["transferred"] or r["status"] == "transferred"),
            "pending": sum(1 for r in rows if r["status"] in self._ATTENTION_STATUSES),
            "account_username": rows[-1]["account_username"],
        }

    def unresolved_alerts(self, limit: int = 20) -> List[Dict[str, Any]]:
        with db_manager.session_scope() as session:
            rows = session.query(OperationalAlert).filter(
                OperationalAlert.resolved == False
            ).order_by(OperationalAlert.created_at.desc()).limit(limit).all()
            return [{
                "id": r.id,
                "shop_id": r.shop_raw_id,
                "type": r.alert_type,
                "severity": r.severity,
                "title": r.title,
                "detail": r.detail or "",
                "created_at": r.created_at,
            } for r in rows]

    @staticmethod
    def _parse_extra_metrics(raw: Any) -> Dict[str, Any]:
        if not raw:
            return {}
        if isinstance(raw, dict):
            return raw
        try:
            data = json.loads(str(raw))
        except Exception:
            return {}
        return data if isinstance(data, dict) else {}

    def _serialize_dsr_row(self, row: DsrSnapshot) -> Dict[str, Any]:
        return {
            "shop_id": row.shop_raw_id,
            "description": row.description_score,
            "logistics": row.logistics_score,
            "service": row.service_score,
            "overall_star": getattr(row, "overall_star", None),
            "growth_level": getattr(row, "growth_level", None),
            "evaluation_rank": getattr(row, "evaluation_rank", None),
            "goods_health_score": getattr(row, "goods_health_score", None),
            "service_experience_score": getattr(row, "service_experience_score", None),
            "inquiry_conversion_rate": getattr(row, "inquiry_conversion_rate", None),
            "official_three_min_rate": getattr(row, "official_three_min_rate", None),
            "extra_metrics": self._parse_extra_metrics(getattr(row, "extra_metrics", None)),
            "source": row.source,
            "captured_at": row.captured_at,
        }

    def latest_dsr(self, shop_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """无快照时返回空列表；UI 必须展示待接入，不得填默认分。"""
        with db_manager.session_scope() as session:
            q = session.query(DsrSnapshot)
            if shop_id and shop_id != "all":
                q = q.filter(DsrSnapshot.shop_raw_id == str(shop_id))
            rows = q.order_by(DsrSnapshot.captured_at.desc()).all()
            seen = set()
            out = []
            for r in rows:
                if r.shop_raw_id in seen:
                    continue
                seen.add(r.shop_raw_id)
                out.append(self._serialize_dsr_row(r))
            return out

    @staticmethod
    def _dsr_metric_presence(row: Dict[str, Any]) -> Dict[str, bool]:
        return {
            "classic_dsr": any(row.get(k) is not None for k in ("description", "logistics", "service")),
            "overall_star": row.get("overall_star") is not None,
            "growth_level": bool(str(row.get("growth_level") or "").strip()),
            "evaluation_rank": bool(str(row.get("evaluation_rank") or "").strip()),
            "goods_health_score": row.get("goods_health_score") is not None,
            "service_experience_score": row.get("service_experience_score") is not None,
            "inquiry_conversion_rate": row.get("inquiry_conversion_rate") is not None,
            "official_three_min_rate": row.get("official_three_min_rate") is not None,
        }

    def quality_completeness(
        self,
        shop_id: Optional[str] = None,
        *,
        shop_ids: Optional[Iterable[str]] = None,
        rows: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """质量快照完整度摘要；缺失字段写待接入语义，不补假分。"""
        if rows is None:
            rows = self.latest_dsr(shop_id)
        if shop_ids is not None:
            allowed = {str(x) for x in shop_ids}
            rows = [row for row in rows if str(row.get("shop_id")) in allowed]
        connected = 0
        partial = 0
        full = 0
        for row in rows:
            presence = self._dsr_metric_presence(row)
            present_count = sum(1 for ok in presence.values() if ok)
            if present_count <= 0:
                continue
            connected += 1
            # classic DSR + majority of extended official metrics
            if present_count >= 6 and presence.get("classic_dsr"):
                full += 1
            else:
                partial += 1
        last_captured = max((row.get("captured_at") for row in rows if row.get("captured_at")), default=None)
        return {
            "connected_shops": connected,
            "partial_shops": partial,
            "full_shops": full,
            "snapshot_count": len(rows),
            "last_captured_at": last_captured,
            "source": "connected" if rows else "pending",
        }

    def generate_daily_report(
        self,
        *,
        report_date: Optional[date] = None,
        shop_id: str = "all",
        vault_path: Optional[str] = None,
        root: str = "PDD客服",
    ) -> Dict[str, Any]:
        day = report_date or date.today()
        # 日报统计当天；用查询区间直接处理
        start = datetime.combine(day, datetime.min.time())
        end = start + timedelta(days=1)
        with db_manager.session_scope() as session:
            q = session.query(MessageRecord).filter(MessageRecord.received_at >= start, MessageRecord.received_at < end)
            if shop_id != "all":
                q = q.filter(MessageRecord.shop_raw_id == str(shop_id))
            rows = q.all()
            inbound = len(rows)
            replied = sum(1 for r in rows if r.status == "replied" and r.success)
            transfer = sum(1 for r in rows if r.transferred)
            failed = sum(1 for r in rows if r.status == "failed" or r.success is False)
            times = [r.response_time_ms for r in rows if r.response_time_ms is not None and r.success]
            three = round(sum(v <= 180000 for v in times) / len(times) * 100, 1) if times else None
            avg = int(sum(times) / len(times)) if times else None
            dsr = self.latest_dsr(None if shop_id == "all" else shop_id)

            title = f"拼多多客服运营日报 {day.isoformat()}"
            def pct(v): return "暂无数据" if v is None else f"{v}%"
            def duration(ms):
                if ms is None: return "暂无数据"
                sec = ms / 1000
                return f"{sec:.1f} 秒" if sec < 60 else f"{sec/60:.1f} 分钟"
            lines = [
                f"# {title}", "",
                f"> 范围：{'全部店铺' if shop_id == 'all' else shop_id}｜生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}", "",
                "## 今日核心指标", "",
                "| 指标 | 结果 |", "|---|---:|",
                f"| 收到买家消息 | {inbound} |",
                f"| 成功自动回复 | {replied} |",
                f"| 3分钟回复率 | {pct(three)} |",
                f"| 平均响应时间 | {duration(avg)} |",
                f"| 转人工 | {transfer} |",
                f"| 失败/异常 | {failed} |", "",
                "## DSR", "",
            ]
            if dsr:
                lines += [
                    "| 店铺 | 描述 | 物流 | 服务 | 综合星级 | 成长层级 | 评价排名 | 商品体检 | 服务体验 | 询单转化 | 官方3分钟 | 来源 |",
                    "|---|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---|",
                ]
                for d in dsr:
                    lines.append(
                        "| {shop} | {desc} | {logi} | {svc} | {star} | {growth} | {rank} | {health} | {sexp} | {conv} | {three} | {src} |".format(
                            shop=d.get("shop_id"),
                            desc=d.get("description") if d.get("description") is not None else "-",
                            logi=d.get("logistics") if d.get("logistics") is not None else "-",
                            svc=d.get("service") if d.get("service") is not None else "-",
                            star=d.get("overall_star") if d.get("overall_star") is not None else "-",
                            growth=d.get("growth_level") or "-",
                            rank=d.get("evaluation_rank") or "-",
                            health=d.get("goods_health_score") if d.get("goods_health_score") is not None else "-",
                            sexp=d.get("service_experience_score") if d.get("service_experience_score") is not None else "-",
                            conv=d.get("inquiry_conversion_rate") if d.get("inquiry_conversion_rate") is not None else "-",
                            three=d.get("official_three_min_rate") if d.get("official_three_min_rate") is not None else "-",
                            src=d.get("source") or "-",
                        )
                    )
            else:
                lines.append("> 店铺质量快照（经典 DSR/扩展评分）尚未接入，系统不会生成虚假分值。")

            # 官方「服务数据」章节（拼多多商家后台官方口径）
            from database.service_data_service import service_data_service

            sd_snaps = []
            if str(shop_id) != "all":
                snap = service_data_service.latest(str(shop_id))
                if snap:
                    sd_snaps.append(snap)
            else:
                seen_sid = set()
                for arow in db_manager.get_all_accounts_with_details() or []:
                    if str(arow.get("channel_name") or "pinduoduo") != "pinduoduo":
                        continue
                    sid = str(arow.get("shop_id") or "")
                    if not sid or sid in seen_sid:
                        continue
                    seen_sid.add(sid)
                    snap = service_data_service.latest(sid)
                    if snap:
                        sd_snaps.append(snap)

            lines += ["", "## 官方服务数据", ""]
            official_below = []
            if sd_snaps:
                lines += [
                    "| 店铺 | 3分钟回复率 | 考核线 | 30秒回复率 | 平均响应 | 服务体验分 | 店铺评分 | 层级 |",
                    "|---|---:|---:|---:|---:|---:|---:|---|",
                ]
                for snap in sd_snaps:
                    ov = snap.get("overview") or {}
                    ss = snap.get("serve_score") or {}
                    ms = snap.get("mall_score") or {}
                    r3 = ov.get("manu_reply_rate_3min")
                    thr = ov.get("reply_rate_3min_threshold")
                    if r3 is not None and thr is not None and r3 < thr:
                        official_below.append((snap.get("shop_id"), r3, thr))
                    art = ov.get("artificial_response_time")
                    art_txt = "—"
                    if art is not None:
                        art_txt = f"{art:.0f} 秒" if art < 60 else f"{art/60:.1f} 分"
                    lines.append(
                        "| {shop} | {r3} | {thr} | {r30} | {art} | {ss} | {ms} | {lv} |".format(
                            shop=snap.get("shop_id"),
                            r3=f"{r3}%" if r3 is not None else "—",
                            thr=f"{thr}%" if thr is not None else "—",
                            r30=f"{ov.get('manu_reply_rate_30s')}%" if ov.get("manu_reply_rate_30s") is not None else "—",
                            art=art_txt,
                            ss=round(ss.get("cstmr_serv_score"), 2) if ss.get("cstmr_serv_score") is not None else "—",
                            ms=round(ms.get("mall_score"), 1) if ms.get("mall_score") is not None else "—",
                            lv=f"L{ms.get('mall_level')}" if ms.get("mall_level") is not None else "—",
                        )
                    )
                # 平台短板项（数据赋能运营）
                all_items = []
                for snap in sd_snaps:
                    for it in (snap.get("mall_score") or {}).get("improvement_items") or []:
                        all_items.append(f"{it.get('dimension')}·{it.get('name')}")
                if all_items:
                    lines += ["", f"> 平台建议优先提升的短板项：{'、'.join(all_items[:6])}"]
            else:
                lines.append("> 官方服务数据尚未同步 — 在「数据洞察 · 服务数据」页点击同步后，日报将展示官方 3 分钟回复率、服务体验分与数据赋能运营评分。")

            lines += ["", "## 风险与建议", ""]
            for sid, r3, thr in official_below:
                lines.append(f"- 【官方口径】店铺 {sid} 的 3 分钟人工回复率 **{r3}%** 低于考核线 **{thr}%**，将影响店铺权重，请立即核查排班与自动回复覆盖率。")
            if failed:
                lines.append(f"- 有 **{failed}** 条回复失败，请检查连接、Cookie 和 LLM。")
            if transfer:
                lines.append(f"- 有 **{transfer}** 条转人工，请复盘高频售后问题并补充知识库。")
            if inbound == 0:
                lines.append("- 今日没有记录到买家消息；如店铺有咨询，请检查自动回复连接是否在线。")
            if not failed and not transfer and inbound:
                lines.append("- 今日自动化运行平稳，未发现明显异常。")
            content = "\n".join(lines) + "\n"
            try:
                from database.diagnosis_service import diagnosis_service
                latest = diagnosis_service.latest_diagnosis(shop_id=str(shop_id))
                open_actions = diagnosis_service.list_action_items(
                    shop_id=None if str(shop_id) == "all" else str(shop_id),
                    status="open",
                    limit=30,
                )
                content = diagnosis_service.enhance_daily_report_markdown(
                    content, diagnosis=latest, actions=open_actions,
                )
            except Exception:
                # 日报核心统计优先；诊断增强失败不影响主流程
                pass

            output_path = None
            if vault_path:
                folder = Path(vault_path).expanduser() / root / "运营日报"
                folder.mkdir(parents=True, exist_ok=True)
                output = folder / f"{day.isoformat()}-拼多多客服运营日报.md"
                output.write_text(content, encoding="utf-8")
                output_path = str(output)

            existing = session.query(DailyReport).filter(
                DailyReport.report_date == day.isoformat(),
                DailyReport.shop_raw_id == str(shop_id),
            ).first()
            if existing:
                existing.title = title
                existing.content_markdown = content
                existing.output_path = output_path
            else:
                session.add(DailyReport(
                    report_date=day.isoformat(),
                    shop_raw_id=str(shop_id),
                    title=title,
                    content_markdown=content,
                    output_path=output_path,
                ))
            return {"title": title, "content": content, "output_path": output_path}


    def save_dsr_snapshot(
        self,
        shop_id: str,
        *,
        description: Optional[float] = None,
        logistics: Optional[float] = None,
        service: Optional[float] = None,
        overall_star: Optional[float] = None,
        growth_level: Optional[str] = None,
        evaluation_rank: Optional[str] = None,
        goods_health_score: Optional[float] = None,
        service_experience_score: Optional[float] = None,
        inquiry_conversion_rate: Optional[float] = None,
        official_three_min_rate: Optional[float] = None,
        extra_metrics: Optional[Dict[str, Any]] = None,
        source: str = "pdd_mms_browser",
        source_payload: Optional[str] = None,
        captured_at: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """写入一条真实质量快照；至少需要一个有效指标，禁止写全空假数据。"""
        metrics = {
            "description": description,
            "logistics": logistics,
            "service": service,
            "overall_star": overall_star,
            "growth_level": (str(growth_level).strip()[:80] if growth_level not in (None, "") else None),
            "evaluation_rank": (str(evaluation_rank).strip()[:120] if evaluation_rank not in (None, "") else None),
            "goods_health_score": goods_health_score,
            "service_experience_score": service_experience_score,
            "inquiry_conversion_rate": inquiry_conversion_rate,
            "official_three_min_rate": official_three_min_rate,
        }
        extra = extra_metrics if isinstance(extra_metrics, dict) else {}
        if all(v is None for v in metrics.values()) and not extra:
            raise ValueError("店铺质量快照不能全为空")
        when = captured_at or datetime.now()
        extra_json = json.dumps(extra, ensure_ascii=False, separators=(",", ":")) if extra else None
        with db_manager.session_scope() as session:
            row = DsrSnapshot(
                shop_raw_id=str(shop_id),
                description_score=metrics["description"],
                logistics_score=metrics["logistics"],
                service_score=metrics["service"],
                overall_star=metrics["overall_star"],
                growth_level=metrics["growth_level"],
                evaluation_rank=metrics["evaluation_rank"],
                goods_health_score=metrics["goods_health_score"],
                service_experience_score=metrics["service_experience_score"],
                inquiry_conversion_rate=metrics["inquiry_conversion_rate"],
                official_three_min_rate=metrics["official_three_min_rate"],
                extra_metrics=extra_json,
                source=str(source or "pdd_mms_browser")[:80],
                source_payload=(source_payload or None),
                captured_at=when,
            )
            session.add(row)
            session.flush()
            payload = self._serialize_dsr_row(row)
            payload["id"] = row.id
            return payload

    def sync_shop_dsr(self, shop_id: str, *, user_id: Optional[str] = None, prefer_browser: bool = True) -> Dict[str, Any]:
        """对单个店铺执行真实 DSR 采集并落库。"""
        from Channel.pinduoduo.utils.API.dsr_manager import DsrAPIError, DsrManager

        account = None
        if user_id:
            account = db_manager.get_account("pinduoduo", str(shop_id), str(user_id))
        if not account:
            for row in db_manager.get_all_accounts_with_details() or []:
                if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
                    continue
                if str(row.get("shop_id")) != str(shop_id):
                    continue
                candidate = db_manager.get_account("pinduoduo", str(shop_id), str(row.get("user_id")))
                if candidate and candidate.get("credentials_available"):
                    account = candidate
                    break
        if not account:
            raise RuntimeError(f"店铺 {shop_id} 没有可用的拼多多登录态，请先重新验证")

        manager = DsrManager(
            shop_id=str(shop_id),
            user_id=str(account["user_id"]),
            prefer_browser=prefer_browser,
        )
        try:
            fetched = manager.fetch_dsr()
        except DsrAPIError as exc:
            self.create_alert(
                "dsr",
                "DSR 采集失败",
                str(exc)[:500],
                shop_id=str(shop_id),
                severity="warning",
            )
            raise
        saved = self.save_dsr_snapshot(
            str(shop_id),
            description=fetched.get("description"),
            logistics=fetched.get("logistics"),
            service=fetched.get("service"),
            overall_star=fetched.get("overall_star"),
            growth_level=fetched.get("growth_level"),
            evaluation_rank=fetched.get("evaluation_rank"),
            goods_health_score=fetched.get("goods_health_score"),
            service_experience_score=fetched.get("service_experience_score"),
            inquiry_conversion_rate=fetched.get("inquiry_conversion_rate"),
            official_three_min_rate=fetched.get("official_three_min_rate"),
            extra_metrics=fetched.get("extra_metrics") if isinstance(fetched.get("extra_metrics"), dict) else None,
            source=str(fetched.get("source") or "pdd_mms_browser"),
            source_payload=fetched.get("source_payload"),
            captured_at=fetched.get("captured_at"),
        )
        # 同步成功后清理该店未解决的 DSR/质量快照失败告警
        self.resolve_alerts_by_type("dsr", shop_id=str(shop_id))
        self.resolve_alerts_by_type("dsr", title_contains="定时")
        return {
            "shop_id": str(shop_id),
            "status": "ok",
            "snapshot": saved,
            "endpoint_path": fetched.get("endpoint_path"),
            "referer_path": fetched.get("referer_path"),
        }

    def sync_all_dsr(
        self,
        *,
        shop_ids: Optional[Iterable[str]] = None,
        prefer_browser: bool = True,
        delay_seconds: float = 1.5,
    ) -> Dict[str, Any]:
        """串行同步多个店铺 DSR，店铺间短间隔节流。"""
        import time

        if shop_ids is None:
            rows = db_manager.get_all_accounts_with_details() or []
            seen = set()
            targets = []
            for row in rows:
                if str(row.get("channel_name") or "pinduoduo") != "pinduoduo":
                    continue
                sid = str(row.get("shop_id") or "")
                if not sid or sid in seen:
                    continue
                seen.add(sid)
                targets.append(sid)
        else:
            targets = [str(x) for x in shop_ids if str(x)]

        results = []
        ok = 0
        failed = 0
        for index, sid in enumerate(targets):
            if index and delay_seconds > 0:
                time.sleep(float(delay_seconds))
            try:
                item = self.sync_shop_dsr(sid, prefer_browser=prefer_browser)
                results.append(item)
                ok += 1
            except Exception as exc:
                failed += 1
                results.append({
                    "shop_id": sid,
                    "status": "error",
                    "error": str(exc)[:300],
                })
        return {
            "total": len(targets),
            "ok": ok,
            "failed": failed,
            "items": results,
        }



operations_service = OperationsService()
