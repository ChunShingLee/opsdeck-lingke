"""官方「服务数据 / 数据赋能运营」存储服务。

数据来自拼多多商家后台真实接口（ServiceDataManager 浏览器只读采集），
存入 service_snapshots（最新快照）与 service_data_daily（近 30 天日序列）。
本服务是唯一入口：诊断、日报、数据洞察统一从这里取官方口径。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from database import db_manager
from database.models import ServiceDataDaily, ServiceSnapshot
from utils.logger_loguru import get_logger

logger = get_logger("ServiceDataService")


class ServiceDataService:
    """官方服务数据的同步与查询入口；禁止 UI 自己拼假数据。"""

    # ---------- 写入 ----------

    def save_collection(self, shop_id: str, fetched: Dict[str, Any]) -> Dict[str, Any]:
        """把一次采集结果落库：快照 insert，日序列按 (shop, date) upsert。"""
        sid = str(shop_id)
        captured_at = fetched.get("captured_at") or datetime.now()
        overview = fetched.get("overview") if isinstance(fetched.get("overview"), dict) else {}
        serve = fetched.get("serve_score") if isinstance(fetched.get("serve_score"), dict) else {}
        mall = fetched.get("mall_score") if isinstance(fetched.get("mall_score"), dict) else {}
        daily = fetched.get("daily") if isinstance(fetched.get("daily"), list) else []

        dimensions = mall.get("dimensions") if isinstance(mall.get("dimensions"), dict) else {}

        def _dim_pct(name: str) -> Optional[float]:
            node = dimensions.get(name)
            return node.get("pct") if isinstance(node, dict) else None

        # 各维度改进项合并成 JSON 存档（名称+分位+是否预警）
        improvement_items: List[Dict[str, Any]] = []
        for alias, label in (
            ("goods_quality", "商品质量"),
            ("promotion_capacity", "营销能力"),
            ("service_quality", "服务质量"),
            ("user_viscosity", "用户粘性"),
        ):
            node = dimensions.get(alias)
            if not isinstance(node, dict):
                continue
            for item in node.get("improvements") or []:
                improvement_items.append({
                    "dimension": label,
                    "name": item.get("name"),
                    "score": item.get("score"),
                    "in_danger": bool(item.get("in_danger")),
                })

        with db_manager.session_scope() as session:
            snapshot = ServiceSnapshot(
                shop_raw_id=sid,
                consult_user_cnt=overview.get("consult_user_cnt"),
                receive_user_cnt=overview.get("receive_user_cnt"),
                manu_reply_rate_3min=overview.get("manu_reply_rate_3min"),
                manu_reply_rate_30s=overview.get("manu_reply_rate_30s"),
                artificial_response_time=overview.get("artificial_response_time"),
                reply_rate_3min_threshold=overview.get("reply_rate_3min_threshold"),
                unsatisfied_serve_cnt=overview.get("unsatisfied_serve_cnt"),
                serve_refund_cnt=overview.get("serve_refund_cnt"),
                complain_cs_user_cnt=overview.get("complain_cs_user_cnt"),
                overview_compare=json.dumps(overview.get("compare") or {}, ensure_ascii=False) if overview.get("compare") else None,
                cstmr_serv_score=serve.get("cstmr_serv_score"),
                cstmr_serv_rank=serve.get("cstmr_serv_rank"),
                sp_lm_score=serve.get("sp_lm_score"),
                fh_lm_score=serve.get("fh_lm_score"),
                wl_lm_score=serve.get("wl_lm_score"),
                jcfw_lm_score=serve.get("jcfw_lm_score"),
                atti_lm_score=serve.get("atti_lm_score"),
                pt_help_rate_1m=serve.get("pt_help_rate_1m"),
                mall_level=mall.get("mall_level"),
                mall_score=mall.get("mall_score"),
                cfm_ordr_amt=mall.get("cfm_ordr_amt"),
                goods_quality_pct=_dim_pct("goods_quality"),
                promotion_capacity_pct=_dim_pct("promotion_capacity"),
                service_quality_pct=_dim_pct("service_quality"),
                hot_problems=json.dumps(serve.get("hot_problems") or [], ensure_ascii=False),
                improvement_items=json.dumps(improvement_items, ensure_ascii=False),
                source=str(fetched.get("source") or "pdd_mms_browser")[:80],
                captured_at=captured_at,
            )
            session.add(snapshot)

            upserted = 0
            for row in daily:
                if not isinstance(row, dict) or not row.get("stat_date"):
                    continue
                existed = session.query(ServiceDataDaily).filter(
                    ServiceDataDaily.shop_raw_id == sid,
                    ServiceDataDaily.stat_date == str(row["stat_date"]),
                ).first()
                values = dict(
                    consult_user_cnt=row.get("consult_user_cnt"),
                    need_manu_reply_cnt=row.get("need_manu_reply_cnt"),
                    receive_user_cnt=row.get("receive_user_cnt"),
                    manu_reply_rate_3min=row.get("manu_reply_rate_3min"),
                    manu_reply_rate_30s=row.get("manu_reply_rate_30s"),
                    artificial_response_time=row.get("artificial_response_time"),
                    avg_reply_30s_rate_total=row.get("avg_reply_30s_rate_total"),
                    reply_30s_rate_rank=row.get("reply_30s_rate_rank"),
                    captured_at=captured_at,
                )
                if existed:
                    for key, value in values.items():
                        setattr(existed, key, value)
                else:
                    session.add(ServiceDataDaily(shop_raw_id=sid, stat_date=str(row["stat_date"]), **values))
                upserted += 1

        logger.info(f"店铺 {sid} 服务数据落库：快照 1 条，日序列 {upserted} 天")
        return {"snapshot_days": upserted}

    # ---------- 同步 ----------

    def _resolve_account(self, shop_id: str, user_id: Optional[str] = None) -> Dict[str, Any]:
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
        return account

    def sync_shop_service_data(self, shop_id: str, *, user_id: Optional[str] = None) -> Dict[str, Any]:
        """对单个店铺执行官方服务数据采集并落库。"""
        from Channel.pinduoduo.utils.API.service_data_manager import (
            ServiceDataAPIError,
            ServiceDataManager,
        )

        account = self._resolve_account(shop_id, user_id)
        manager = ServiceDataManager(shop_id=str(shop_id), user_id=str(account["user_id"]))
        try:
            fetched = manager.fetch_service_data()
        except ServiceDataAPIError as exc:
            self._create_alert(shop_id, str(exc)[:500])
            raise
        self.save_collection(str(shop_id), fetched)
        self._resolve_alerts(shop_id)
        return {
            "shop_id": str(shop_id),
            "status": "ok",
            "hit_count": fetched.get("hit_count"),
            "daily_days": len(fetched.get("daily") or []),
            "captured_at": (fetched.get("captured_at") or datetime.now()).isoformat(timespec="seconds"),
        }

    def sync_all_service_data(
        self,
        *,
        shop_ids: Optional[Iterable[str]] = None,
        delay_seconds: float = 2.0,
    ) -> Dict[str, Any]:
        """串行同步多个店铺，店铺间短间隔节流（避免触发平台并发保护）。"""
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
                results.append(self.sync_shop_service_data(sid))
                ok += 1
            except Exception as exc:
                failed += 1
                results.append({"shop_id": sid, "status": "error", "error": str(exc)[:300]})
        return {"total": len(targets), "ok": ok, "failed": failed, "items": results}

    # ---------- 查询 ----------

    def latest(self, shop_id: str) -> Optional[Dict[str, Any]]:
        """最新一次官方服务数据快照（含体验分/店铺评分/热点问题/改进项）。"""
        with db_manager.session_scope() as session:
            row = session.query(ServiceSnapshot).filter(
                ServiceSnapshot.shop_raw_id == str(shop_id)
            ).order_by(ServiceSnapshot.captured_at.desc()).first()
            if not row:
                return None
            return self._serialize_snapshot(row)

    def trend(self, shop_id: str, days: int = 30) -> List[Dict[str, Any]]:
        """官方近 N 天日序列（按日期升序）。"""
        days = max(1, min(int(days or 30), 90))
        cutoff = (datetime.now() - timedelta(days=days + 1)).strftime("%Y-%m-%d")
        with db_manager.session_scope() as session:
            rows = session.query(ServiceDataDaily).filter(
                ServiceDataDaily.shop_raw_id == str(shop_id),
                ServiceDataDaily.stat_date >= cutoff,
            ).order_by(ServiceDataDaily.stat_date.asc()).all()
            return [self._serialize_daily(row) for row in rows]

    def has_data(self, shop_id: str) -> bool:
        with db_manager.session_scope() as session:
            return session.query(ServiceSnapshot.id).filter(
                ServiceSnapshot.shop_raw_id == str(shop_id)
            ).first() is not None

    # ---------- 序列化 ----------

    @staticmethod
    def _json_list(raw: Optional[str]) -> List[Any]:
        if not raw:
            return []
        try:
            value = json.loads(raw)
            return value if isinstance(value, list) else []
        except (TypeError, ValueError):
            return []

    @staticmethod
    def _json_dict(raw: Optional[str]) -> Dict[str, Any]:
        if not raw:
            return {}
        try:
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def _serialize_snapshot(self, row: ServiceSnapshot) -> Dict[str, Any]:
        return {
            "id": row.id,
            "shop_id": row.shop_raw_id,
            "overview": {
                "consult_user_cnt": row.consult_user_cnt,
                "receive_user_cnt": row.receive_user_cnt,
                "manu_reply_rate_3min": row.manu_reply_rate_3min,
                "manu_reply_rate_30s": row.manu_reply_rate_30s,
                "artificial_response_time": row.artificial_response_time,
                "reply_rate_3min_threshold": row.reply_rate_3min_threshold,
                "unsatisfied_serve_cnt": row.unsatisfied_serve_cnt,
                "serve_refund_cnt": row.serve_refund_cnt,
                "complain_cs_user_cnt": row.complain_cs_user_cnt,
                "compare": self._json_dict(row.overview_compare),
            },
            "serve_score": {
                "cstmr_serv_score": row.cstmr_serv_score,
                "cstmr_serv_rank": row.cstmr_serv_rank,
                "sp_lm_score": row.sp_lm_score,
                "fh_lm_score": row.fh_lm_score,
                "wl_lm_score": row.wl_lm_score,
                "jcfw_lm_score": row.jcfw_lm_score,
                "atti_lm_score": row.atti_lm_score,
                "pt_help_rate_1m": row.pt_help_rate_1m,
                "hot_problems": self._json_list(row.hot_problems),
            },
            "mall_score": {
                "mall_level": row.mall_level,
                "mall_score": row.mall_score,
                "cfm_ordr_amt": row.cfm_ordr_amt,
                "goods_quality_pct": row.goods_quality_pct,
                "promotion_capacity_pct": row.promotion_capacity_pct,
                "service_quality_pct": row.service_quality_pct,
                "improvement_items": self._json_list(row.improvement_items),
            },
            "source": row.source,
            "captured_at": row.captured_at.isoformat(timespec="seconds") if row.captured_at else None,
        }

    @staticmethod
    def _serialize_daily(row: ServiceDataDaily) -> Dict[str, Any]:
        return {
            "stat_date": row.stat_date,
            "consult_user_cnt": row.consult_user_cnt,
            "need_manu_reply_cnt": row.need_manu_reply_cnt,
            "receive_user_cnt": row.receive_user_cnt,
            "manu_reply_rate_3min": row.manu_reply_rate_3min,
            "manu_reply_rate_30s": row.manu_reply_rate_30s,
            "artificial_response_time": row.artificial_response_time,
            "avg_reply_30s_rate_total": row.avg_reply_30s_rate_total,
            "reply_30s_rate_rank": row.reply_30s_rate_rank,
        }

    # ---------- 告警 ----------

    def _create_alert(self, shop_id: str, detail: str) -> None:
        try:
            from database.operations_service import operations_service

            operations_service.create_alert(
                "service_data",
                "服务数据采集失败",
                detail,
                shop_id=str(shop_id),
                severity="warning",
            )
        except Exception as exc:
            logger.warning(f"服务数据告警写入失败: {str(exc)[:120]}")

    def _resolve_alerts(self, shop_id: str) -> None:
        try:
            from database.operations_service import operations_service

            operations_service.resolve_alerts_by_type("service_data", shop_id=str(shop_id))
        except Exception as exc:
            logger.warning(f"服务数据告警清理失败: {str(exc)[:120]}")


service_data_service = ServiceDataService()
