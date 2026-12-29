"""拼多多商家后台订单域只读适配器。

这些接口来自已登录商家后台，可能随平台版本变化。适配器只返回最小必要、
脱敏后的运营字段，不返回完整响应，不保存买家联系方式或地址。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from ..base_request import BaseRequest


class CommerceAPIError(RuntimeError):
    pass


def _text(value: Any, limit: int = 500) -> Optional[str]:
    if value is None:
        return None
    value = str(value).strip()
    return value[:limit] if value else None


_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.IGNORECASE)
_ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[0-9Xx](?!\d)")


def _safe_text(value: Any, limit: int = 500) -> Optional[str]:
    """Keep operational text while redacting common contact/identity PII."""
    text = _text(value, limit)
    if not text:
        return None
    text = _MOBILE_RE.sub("[手机号已脱敏]", text)
    text = _EMAIL_RE.sub("[邮箱已脱敏]", text)
    return _ID_CARD_RE.sub("[证件号已脱敏]", text)


def _operational_text(value: Any, limit: int = 500) -> Optional[str]:
    """Redact free text and resolve merchant-SPA presentation placeholders."""
    text = _safe_text(value, limit)
    if not text:
        return None
    return re.sub(
        r"(?:\$\{\s*time\s*\}|\{\{\s*time\s*\}\}|\$time\$)",
        "到期",
        text,
        flags=re.IGNORECASE,
    )


def _first_text(
    item: Dict[str, Any], keys: Iterable[str], *, limit: int = 160, safe: bool = False
) -> Optional[str]:
    """Return the first present platform field while preserving numeric zero values."""
    cleaner = _safe_text if safe else _text
    for key in keys:
        if key not in item:
            continue
        value = cleaner(item.get(key), limit)
        if value is not None:
            return value
    return None


def _int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _datetime(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        try:
            number = float(value)
            if number > 100000000000:
                number /= 1000
            return datetime.fromtimestamp(number)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip().replace("Z", "+00:00")
    for candidate in (text, text.replace("/", "-")):
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _deadline(seconds: Optional[int], explicit: Any = None) -> Optional[datetime]:
    parsed = _datetime(explicit)
    if parsed:
        return parsed
    if seconds is None or seconds < 0:
        return None
    return datetime.now() + timedelta(seconds=seconds)


def _masked_alias(value: Any) -> Optional[str]:
    text = _text(value, 80)
    if not text:
        return None
    if len(text) == 1:
        return "*"
    if len(text) == 2:
        return text[0] + "*"
    return text[0] + "*" * min(len(text) - 2, 4) + text[-1]


def _action_names(actions: Any) -> str:
    names: List[str] = []
    source: Iterable[Any]
    if isinstance(actions, dict):
        source = actions.values()
    elif isinstance(actions, list):
        source = actions
    else:
        source = []
    for item in source:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("name") or item.get("text") or item.get("title") or item.get("actionName")
        else:
            name = None
        clean = _text(name, 80)
        if clean and clean not in names:
            names.append(clean)
    return json.dumps(names[:20], ensure_ascii=False)


class CommerceManager(BaseRequest):
    BASE = "https://mms.pinduoduo.com"

    def __init__(self, shop_id: str, user_id: str, cookies=None, *, prefer_browser: bool = True):
        super().__init__(shop_id=shop_id, user_id=user_id)
        self.prefer_browser = bool(prefer_browser)
        self.max_retries = 0  # 商家订单域禁止自动重试，避免触发平台频控
        if cookies:
            self.update_cookies(cookies)

    def _headers(self, referer_path: str) -> Dict[str, str]:
        anti_content = self.cookies.get("anti_content") or self.cookies.get("anti-content") or ""
        headers = {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json;charset=UTF-8",
            "origin": self.BASE,
            "referer": f"{self.BASE}{referer_path}",
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
        }
        if anti_content:
            headers["anti-content"] = str(anti_content)
        return headers

    @staticmethod
    def _result(response: Any, endpoint: str) -> Dict[str, Any]:
        if not isinstance(response, dict):
            raise CommerceAPIError(f"{endpoint} 未返回有效 JSON")
        success = response.get("success")
        error_code = response.get("error_code") or response.get("errorCode")
        success_codes = {None, 0, "0", 1000000, "1000000"}
        if success is False or (success is not True and error_code not in success_codes):
            message = response.get("errorMsg") or response.get("error_msg") or response.get("message") or "平台接口返回失败"
            raise CommerceAPIError(f"{endpoint}：{str(message)[:200]}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise CommerceAPIError(f"{endpoint} 响应结构已变化")
        return result

    def _browser_response(self, path: str, referer_path: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        credentials = self._get_account_credentials()
        if not credentials or not credentials[0]:
            raise CommerceAPIError("没有可复用的浏览器登录会话")
        from Channel.pinduoduo.pdd_login import capture_merchant_api_response
        from utils.async_helper import run_async_in_thread
        try:
            return run_async_in_thread(
                capture_merchant_api_response(
                    str(credentials[0]), path, referer_path, request_payload=payload
                ),
                timeout=75.0,
            )
        except Exception as exc:
            raise CommerceAPIError(f"{path} 浏览器只读同步失败：{str(exc)[:200]}") from exc

    def _post(
        self,
        path: str,
        payload: Dict[str, Any],
        referer_path: str,
        *,
        browser_overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        # 页面自身发出的请求包含平台当前字段和动态风控信息。只覆盖分页/筛选，
        # 不用本地旧版完整请求体替换页面请求。
        if self.prefer_browser:
            return self._result(self._browser_response(path, referer_path, browser_overrides), path)
        response = self.post(f"{self.BASE}{path}", json_data=payload, headers=self._headers(referer_path))
        try:
            return self._result(response, path)
        except CommerceAPIError as exc:
            if "频繁" not in str(exc) and "响应结构" not in str(exc):
                raise
            return self._result(self._browser_response(path, referer_path, browser_overrides), path)

    def _get(self, path: str, referer_path: str) -> Dict[str, Any]:
        response = self.get(f"{self.BASE}{path}", headers=self._headers(referer_path))
        return self._result(response, path)

    def list_orders(self, *, page: int = 1, page_size: int = 50, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {
            "orderType": 0, "afterSaleType": 0, "remarkStatus": 0, "urgeShippingStatus": 0,
            "groupStartTime": None, "groupEndTime": None, "pageNumber": max(1, int(page)),
            "pageSize": min(max(1, int(page_size)), 100), "sortType": 1, "mobile": 0,
        }
        payload.update(filters or {})
        browser_overrides = {"pageNumber": payload["pageNumber"], "pageSize": payload["pageSize"]}
        browser_overrides.update(filters or {})
        result = self._post(
            "/mangkhut/mms/recentOrderList", payload, "/orders/list",
            browser_overrides=browser_overrides,
        )
        items = result.get("pageItems") if isinstance(result.get("pageItems"), list) else []
        return {
            "items": [item for item in (self._normalize_order(x) for x in items) if item],
            "total": _int(result.get("totalItemNum")) or 0,
            "has_more": _bool(result.get("hasMore")),
        }

    def order_counts(self) -> Dict[str, Any]:
        return self._post("/mars/app/order/statisticWithType", {}, "/orders/list")

    def list_after_sales(self, *, page: int = 1, page_size: int = 50, quick_search_type: int = 7, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {"pageSize": min(max(1, int(page_size)), 100), "pageNumber": max(1, int(page)), "quickSearchType": int(quick_search_type), "orderByCreatedAtDesc": True, "mallRemarkStatus": 0, "mallRemarkTag": 0}
        payload.update(filters or {})
        browser_overrides = {
            "pageNumber": payload["pageNumber"], "pageSize": payload["pageSize"],
            "quickSearchType": payload["quickSearchType"],
        }
        browser_overrides.update(filters or {})
        result = self._post(
            "/mercury/mms/afterSales/queryList", payload, "/aftersales/aftersale_list",
            browser_overrides=browser_overrides,
        )
        items = result.get("list") if isinstance(result.get("list"), list) else []
        return {"items": [item for item in (self._normalize_after_sales(x) for x in items) if item], "total": _int(result.get("total")) or 0, "has_more": len(items) >= payload["pageSize"]}

    def after_sales_counts(self) -> Dict[str, Any]:
        counts = self._post("/mercury/mms/afterSales/queryCount", {}, "/aftersales/aftersale_list")
        wait = self._post("/mercury/merchant/afterSales/queryWaitHandleCount", {}, "/aftersales/aftersale_list")
        return {"counts": counts, "wait_handle": wait}

    def list_work_orders(self, *, page: int = 1, page_size: int = 50, service_status: Optional[Any] = None, filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {"serviceStatus": service_status, "problemType": None, "createStartTime": None, "createEndTime": None, "pageNum": max(1, int(page)), "pageSize": min(max(1, int(page_size)), 100)}
        payload.update(filters or {})
        browser_overrides = {"pageNum": payload["pageNum"], "pageSize": payload["pageSize"]}
        if service_status is not None:
            browser_overrides["serviceStatus"] = service_status
        browser_overrides.update(filters or {})
        result = self._post(
            "/strickland/sop/mms/todoList", payload, "/aftersales/work_order/list",
            browser_overrides=browser_overrides,
        )
        items = result.get("dataList") if isinstance(result.get("dataList"), list) else []
        return {"items": [item for item in (self._normalize_ticket(x) for x in items) if item], "total": _int(result.get("total")) or 0, "has_more": len(items) >= payload["pageSize"]}

    def work_order_counts(self) -> Dict[str, Any]:
        return self._post("/strickland/sop/mms/statusCount", {}, "/aftersales/work_order/list")

    def list_appeals(self, *, page: int = 1, page_size: int = 50, kind: str = "aftersales", filters: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        kind = kind if kind in {"order", "bad_order", "aftersales", "reconsideration"} else "aftersales"
        routes = {"order": "/orders/appeals", "bad_order": "/orders/appeals/badOrder", "aftersales": "/orders/appeals/aftersale/order", "reconsideration": "/orders/appeals/aftersale/order"}
        payload = {"needCheckAppeal": True, "pageIndex": max(1, int(page)), "pageSize": min(max(1, int(page_size)), 100), "subAppealQueryType": 0, "orderByPreCheckResultDesc": True, "searchWillExpire": False, "filterNoAppealMarkAndLowPass": False}
        if kind == "reconsideration":
            payload["csmExpReconsiderTabType"] = 1
        payload.update(filters or {})
        browser_overrides = {"pageIndex": payload["pageIndex"], "pageSize": payload["pageSize"]}
        if kind == "reconsideration":
            browser_overrides["csmExpReconsiderTabType"] = 1
        browser_overrides.update(filters or {})
        result = self._post(
            "/auncel/mms/appeal/queryCanAppealInfoList", payload, routes[kind],
            browser_overrides=browser_overrides,
        )
        items = result.get("queryCanAppealInfoDetails") if isinstance(result.get("queryCanAppealInfoDetails"), list) else []
        return {"items": [item for item in (self._normalize_appeal(x, kind) for x in items) if item], "total": _int(result.get("total")) or 0, "has_more": len(items) >= payload["pageSize"]}

    def appeal_statistics(self) -> Dict[str, Any]:
        return self._post("/auncel/mms/appeal/queryAppealStatisticInfo", {}, "/orders/appeals/aftersale/order")

    @staticmethod
    def _normalize_order(item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict): return None
        external_id = _text(item.get("order_sn") or item.get("orderSn"), 160)
        if not external_id: return None
        return {
            "external_id": external_id,
            "status": _first_text(item, ("order_status", "orderStatus"), limit=80),
            "status_name": _first_text(item, (
                "order_status_str", "orderStatusStr", "order_status_name", "orderStatusName",
                "order_status_desc", "orderStatusDesc", "statusName", "statusDesc",
            )),
            "shipping_status": _first_text(item, ("shipping_status", "shippingStatus"), limit=80),
            "shipping_status_name": _first_text(item, (
                "shipping_status_str", "shippingStatusStr", "shipping_status_name",
                "shippingStatusName", "shipping_status_desc", "shippingStatusDesc",
            )),
            "delivery_status": _first_text(item, ("delivery_status", "deliveryStatus"), limit=80),
            "delivery_status_name": _first_text(item, (
                "delivery_status_str", "deliveryStatusStr", "delivery_status_name",
                "deliveryStatusName", "delivery_status_desc", "deliveryStatusDesc",
            )),
            "fulfillment_status": _first_text(item, ("fulfillmentStatus", "fulfillment_status"), limit=80),
            "fulfillment_status_name": _first_text(item, (
                "fulfillmentStatusStr", "fulfillment_status_str", "fulfillmentStatusName",
                "fulfillment_status_name", "fulfillmentStatusDesc", "fulfillment_status_desc",
            )),
            "risk_status": _first_text(item, ("risk_status", "riskStatus"), limit=80),
            "risk_status_name": _first_text(item, (
                "risk_status_str", "riskStatusStr", "risk_status_name", "riskStatusName",
                "risk_status_desc", "riskStatusDesc",
            )),
            "group_status": _first_text(item, ("group_status", "groupStatus"), limit=80),
            "group_status_name": _first_text(item, (
                "group_status_str", "groupStatusStr", "group_status_name", "groupStatusName",
                "group_status_desc", "groupStatusDesc",
            )),
            "goods_id": _first_text(item, ("goods_id", "goodsId"), limit=100),
            "goods_name": _first_text(item, ("goods_name", "goodsName"), limit=500, safe=True),
            "goods_spec": _first_text(item, ("spec", "goodsSpec"), limit=500, safe=True),
            "goods_quantity": _int(item.get("goods_number") if "goods_number" in item else item.get("goodsNumber")),
            "goods_amount": _int(item.get("goods_price") if "goods_price" in item else item.get("goodsPrice")),
            "shipping_amount": _int(item.get("shipping_amount") if "shipping_amount" in item else item.get("shippingAmount")),
            "buyer_alias": _masked_alias(item.get("nickname")),
            "province": _first_text(item, ("province_name", "provinceName"), limit=80),
            "tracking_number": _first_text(item, ("shipping_id", "shippingId"), limit=160),
            "outer_goods_id": _first_text(item, ("out_goods_sn", "outGoodsSn"), limit=160),
            "outer_sku_id": _first_text(item, ("out_sku_sn", "outSkuSn"), limit=160),
            "ordered_at": _datetime(item.get("order_time") or item.get("orderTime")),
            "created_at_source": _datetime(item.get("created_at") or item.get("createdAt")),
        }

    @staticmethod
    def _normalize_after_sales(item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict): return None
        external_id = _text(item.get("id") or item.get("afterSalesId"), 160)
        if not external_id: return None
        remaining = _int(item.get("expireRemainTime"))
        return {"external_id": external_id, "order_external_id": _text(item.get("orderSn"), 160), "ticket_external_id": _text(item.get("ticketId"), 160), "case_type": _text(item.get("afterSalesType"), 100), "type_name": _safe_text(item.get("afterSalesTypeName"), 160), "status": _text(item.get("afterSalesStatus"), 100), "status_name": _first_text(item, ("afterSalesStatusName", "afterSalesStatusDesc", "statusName", "statusDesc"), safe=True), "title": _safe_text(item.get("afterSalesTitle"), 500), "reason_code": _text(item.get("afterSalesReasonCode"), 100), "reason": _safe_text(item.get("afterSalesReasonDesc"), 500), "refund_amount": _int(item.get("refundAmount")), "coupon_amount": _int(item.get("returnCouponAmount")), "order_amount": _int(item.get("orderAmount")), "received_amount": _int(item.get("receiveAmount")), "goods_name": _safe_text(item.get("goodsName"), 500), "goods_spec": _safe_text(item.get("goodsSpec"), 500), "goods_quantity": _int(item.get("goodsNumber")), "thumb_url": _text(item.get("thumbUrl"), 800), "merchant_shipping_status": _safe_text(item.get("sellerAfterSalesShippingStatusDesc") or item.get("sellerAfterSalesShippingStatus"), 160), "reverse_tracking_number": _text(item.get("reverseTrackingNumber") or item.get("reverseShippingId"), 160), "remaining_seconds": remaining, "deadline_at": _deadline(remaining, item.get("merchantProofExpireTime")), "deadline_action": _operational_text(item.get("expireActionDesc"), 500), "available_actions": _action_names(item.get("actions")), "merchant_remark": _safe_text(item.get("mallRemark"), 500), "merchant_remark_tag": _safe_text(item.get("mallRemarkTag"), 160), "opened_at": _datetime(item.get("createdAt")), "closed_at": _datetime(item.get("closeTime"))}

    @staticmethod
    def _normalize_ticket(item: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict): return None
        external_id = _text(item.get("instanceId") or item.get("uid"), 160)
        if not external_id: return None
        return {"external_id": external_id, "order_external_id": _text(item.get("orderSn"), 160), "business_type": _text(item.get("bizType"), 100), "business_type_name": _first_text(item, ("bizTypeName", "businessTypeName", "bizTypeDesc", "businessTypeDesc"), safe=True), "problem_type": _safe_text(item.get("problemType"), 160), "title": _safe_text(item.get("problemTitle"), 500), "status": _text(item.get("status"), 100), "display_status": _safe_text(item.get("externalDisplayName"), 160), "service_domain": _safe_text(item.get("serviceDomain"), 160), "service_domain_name": _first_text(item, ("serviceDomainName", "serviceDomainDesc", "domainName", "domainDesc"), safe=True), "goods_name": _safe_text(item.get("goodsName"), 500), "thumb_url": _text(item.get("thumbUrl"), 800), "punished": _bool(item.get("punished")), "deadline_at": _datetime(item.get("deadline")), "hide_countdown": _bool(item.get("hideCountdownTime")), "opened_at": _datetime(item.get("createdAt"))}

    @staticmethod
    def _normalize_appeal(item: Any, kind: str) -> Optional[Dict[str, Any]]:
        if not isinstance(item, dict): return None
        after_id = _text(item.get("afterSalesId"), 160)
        ticket_id = _text(item.get("ticketSn"), 160)
        order_id = _text(item.get("orderSn"), 160)
        external_id = ":".join(x for x in (kind, after_id, ticket_id, order_id) if x)
        if not external_id: return None
        remaining = _int(item.get("expireRemainTime"))
        forbidden = item.get("subAppealForbiddenReasonCodeMap") or {}
        evidence_required = _bool(item.get("waitAppendPictures")) or "picture" in str(forbidden).lower() or "举证" in str(item.get("subAppealForbiddenReasonDescMap") or "")
        return {"external_id": external_id[:200], "appeal_kind": kind, "order_external_id": order_id, "after_sales_external_id": after_id, "ticket_external_id": ticket_id, "after_sales_type": _text(item.get("afterSalesType"), 100), "after_sales_status": _text(item.get("afterSalesStatus"), 100), "after_sales_status_name": _first_text(item, ("afterSalesStatusName", "afterSalesStatusDesc"), safe=True), "reason_code": _text(item.get("reasonCode"), 100), "reason": _safe_text(item.get("reasonDesc"), 500), "goods_name": _safe_text(item.get("goodsName"), 500), "goods_spec": _safe_text(item.get("goodsSpec"), 500), "thumb_url": _text(item.get("thumbUrl"), 800), "refund_amount": _int(item.get("refundAmount")), "received_amount": _int(item.get("receiveAmount")), "cargo_appeal_amount": _int(item.get("canCargoAppealAmount")), "freight_appeal_amount": _int(item.get("canFreightAppealAmount")), "remaining_seconds": remaining, "deadline_at": _deadline(remaining), "precheck_result": _safe_text(item.get("preCheckAgreeResult"), 160), "hidden": _bool(item.get("hideAppealEntrance")), "temporarily_unavailable": _bool(item.get("temporaryNoAppeal")), "low_pass_rate": _float(item.get("lowPassRate")), "reconsideration": kind == "reconsideration" or _bool(item.get("showReconsider")), "evidence_required": evidence_required, "refunded_at": _datetime(item.get("refundTime"))}
