"""拼多多商家后台「服务数据 / 数据赋能运营」官方只读采集。

与 dsr_manager 的启发式发现不同，这里只调用已确认的真实接口
（2026-07-23 浏览器抓取确认），一次浏览器会话内按 referer 分组批量 fetch：

- /desert/stat/mallServiceOverviewData   服务概览（咨询/接待/3分钟回复率/响应时长/不满评价…）
- /desert/stat/mallMonthServiceData      近 30 天日序列（官方"经营趋势"数据源）
- /desert/stat/mallServiceRealTimeData   实时回复率
- /desert/stat/getMallHourConsultData    24 小时咨询分布
- /sydney/api/mallService/getMallServeScoreV2  服务体验分（商品/发货/物流/基础服务/态度 + 热点问题）
- /sydney/api/mallScore/queryMallScoreInfo     店铺评分·数据赋能运营（层级/总分/四维改进项）

规范化约定：
- 平台率值均为 0-1 小数，统一 *100 存为百分数（0-100，保留 2 位）
- 时长单位为秒，原样保留
- 分数（体验分 0-5、店铺评分 0-100）原样保留
- 无可信字段时失败，绝不返回假数据
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from Channel.pinduoduo.utils.base_request import BaseRequest
from utils.logger_loguru import get_logger

logger = get_logger("ServiceDataManager")


class ServiceDataAPIError(RuntimeError):
    """官方服务数据只读采集失败。"""


# (key, method, path, referer_path)
# referer 分组：同一 referer 页面只打开一次，页内批量 fetch
SERVICE_DATA_ENDPOINTS: Tuple[Tuple[str, str, str, str], ...] = (
    ("overview", "POST", "/desert/stat/mallServiceOverviewData", "/mms-chat/overview/service"),
    ("month", "GET", "/desert/stat/mallMonthServiceData", "/mms-chat/overview/service"),
    ("realtime", "GET", "/desert/stat/mallServiceRealTimeData", "/mms-chat/overview/service"),
    ("hour", "POST", "/desert/stat/getMallHourConsultData", "/mms-chat/overview/service"),
    ("serve_score", "POST", "/sydney/api/mallService/getMallServeScoreV2", "/sycm/goods_quality/help"),
    ("mall_score", "POST", "/sydney/api/mallScore/queryMallScoreInfo", "/home/"),
)


def _num(value: Any) -> Optional[float]:
    """普通数值（人数/时长/分数），无效返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> Optional[int]:
    number = _num(value)
    if number is None:
        return None
    return int(round(number))


def _rate(value: Any) -> Optional[float]:
    """平台率值（0-1 小数）→ 0-100 百分数；已是百分数的原样返回。"""
    number = _num(value)
    if number is None:
        return None
    if number < 0:
        return None
    if number <= 1.0:
        return round(number * 100.0, 2)
    if number <= 100.0:
        return round(number, 2)
    return None


def _unwrap(payload: Any) -> Optional[Any]:
    """剥离 {success, errorCode, result} 信封；失败返回 None。"""
    if not isinstance(payload, dict):
        return None
    if payload.get("success") is not True:
        return None
    return payload.get("result")


# ---------- 各接口响应 → 规范化 dict ----------

def parse_overview(payload: Any) -> Optional[Dict[str, Any]]:
    result = _unwrap(payload)
    if not isinstance(result, dict):
        return None
    data = {
        "consult_user_cnt": _int(result.get("consultUserCnt")),
        "need_manu_reply_cnt": _int(result.get("needManuReplyConsultUserCnt")),
        "receive_user_cnt": _int(result.get("receiveUserCnt")),
        "manu_reply_rate_3min": _rate(result.get("manuReplyRate3Min")),
        "manu_reply_rate_30s": _rate(result.get("manuReplyRate30s")),
        "artificial_response_time": _num(result.get("artificialResponseTime")),
        "reply_rate_3min_threshold": _rate(result.get("replyRate3MinThreshold")),
        "unsatisfied_serve_cnt": _int(result.get("unsatisfiedServeScoreCnt")),
        "serve_refund_cnt": _int(result.get("serveRefundCnt")),
        "complain_cs_user_cnt": _int(result.get("complainCsUserCnt")),
    }
    # 环比（相对变化，0-1 小数 → 百分数；可为负）
    compare: Dict[str, Any] = {}
    for key, raw in result.items():
        if not str(key).endswith("Compare"):
            continue
        number = _num(raw)
        if number is None:
            continue
        base = str(key)[: -len("Compare")]
        base_snake = _CAMEL_TO_SNAKE.get(base, base)
        compare[base_snake] = round(number * 100.0, 2) if abs(number) <= 10 else round(number, 2)
    data["compare"] = compare
    if all(v is None for k, v in data.items() if k != "compare") and not compare:
        return None
    return data


_CAMEL_TO_SNAKE = {
    "consultUserCnt": "consult_user_cnt",
    "needManuReplyConsultUserCnt": "need_manu_reply_cnt",
    "receiveUserCnt": "receive_user_cnt",
    "manuReplyRate3Min": "manu_reply_rate_3min",
    "manuReplyRate30s": "manu_reply_rate_30s",
    "artificialResponseTime": "artificial_response_time",
    "unsatisfiedServeScoreCnt": "unsatisfied_serve_cnt",
    "serveRefundCnt": "serve_refund_cnt",
    "complainCsUserCnt": "complain_cs_user_cnt",
}


def parse_month(payload: Any) -> List[Dict[str, Any]]:
    """近 30 天日序列。率值 *100。"""
    result = _unwrap(payload)
    if not isinstance(result, list):
        return []
    rows: List[Dict[str, Any]] = []
    for item in result:
        if not isinstance(item, dict):
            continue
        stat_date = str(item.get("statDate") or "").strip()[:10]
        if not stat_date:
            continue
        rows.append({
            "stat_date": stat_date,
            "consult_user_cnt": _int(item.get("consultUserCnt")),
            "need_manu_reply_cnt": _int(item.get("needManuReplyConsultUserCnt")),
            "receive_user_cnt": _int(item.get("receiveUserCnt")),
            "manu_reply_rate_3min": _rate(item.get("manuReplyRate3Min")),
            "manu_reply_rate_30s": _rate(item.get("manuReplyRate30s")),
            "artificial_response_time": _num(item.get("artificialResponseTime")),
            "avg_reply_30s_rate_total": _rate(item.get("avgReply30sRateTotal")),
            "reply_30s_rate_rank": _int(item.get("reply30sRateStapleRank")),
        })
    return rows


def parse_realtime(payload: Any) -> Optional[Dict[str, Any]]:
    result = _unwrap(payload)
    if not isinstance(result, dict):
        return None
    data = {
        "reply_rate_3min": _rate(result.get("replyRate3Min")),
        "need_reply_user_cnt": _int(result.get("needReplyUserCnt")),
    }
    if all(v is None for v in data.values()):
        return None
    return data


def parse_hour(payload: Any) -> List[Dict[str, Any]]:
    """24 小时咨询分布（已回复/未回复人数）。"""
    result = _unwrap(payload)
    items: List[Any] = []
    if isinstance(result, list):
        items = result
    elif isinstance(result, dict):
        for value in result.values():
            if isinstance(value, list):
                items = value
                break
    rows: List[Dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        rows.append({
            "hour": _int(item.get("hour")) if item.get("hour") is not None else index,
            "reply_user_3min": _int(item.get("replyUser3Min")),
            "un_reply_user_3min": _int(item.get("unReplyUser3Min")),
        })
    return rows


def parse_serve_score(payload: Any) -> Optional[Dict[str, Any]]:
    """服务体验分（0-5 分制）+ 平台介入率 + 热点问题。"""
    result = _unwrap(payload)
    if not isinstance(result, dict):
        return None
    hot_problems: List[Dict[str, Any]] = []
    raw_problems = result.get("hotProblems")
    if isinstance(raw_problems, list):
        for item in raw_problems[:10]:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("probDetail") or "").strip()
            if not title:
                continue
            hot_problems.append({
                "title": title[:40],
                "order_cnt": _int(item.get("clfyOrdrCnt")),
                "order_rate": _rate(item.get("clfyOrdrCntRate")),
            })
    data = {
        "ready_date": str(result.get("readyDate") or "").strip()[:10] or None,
        "cstmr_serv_score": _num(result.get("cstmrServScore")),
        # 排名为 0-1 分位（越小越好），*100 存百分位
        "cstmr_serv_rank": _rate(result.get("cstmrServRank")),
        "sp_lm_score": _num(result.get("spLmScore")),
        "fh_lm_score": _num(result.get("fhLmScore")),
        "wl_lm_score": _num(result.get("wlLmScore")),
        "jcfw_lm_score": _num(result.get("jcfwLmScore")),
        "atti_lm_score": _num(result.get("attiLmScore")),
        "pt_help_rate_1m": _rate(result.get("ptHelpRate1m")),
        "hot_problems": hot_problems,
    }
    if all(v is None for k, v in data.items() if k not in ("ready_date", "hot_problems")) and not hot_problems:
        return None
    return data


def parse_mall_score(payload: Any) -> Optional[Dict[str, Any]]:
    """店铺评分·数据赋能运营：层级/总分/确认收货金额/四维占比与改进项。"""
    result = _unwrap(payload)
    if not isinstance(result, dict):
        return None

    def _dimension(node: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(node, dict):
            return None
        improvements: List[Dict[str, Any]] = []
        raw_list = node.get("lowestScoreVOList")
        if isinstance(raw_list, list):
            for item in raw_list[:5]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                improvements.append({
                    "name": name[:40],
                    "score": _rate(item.get("score")),  # 0-1 分位 → 百分数
                    "in_danger": bool(item.get("isInDanger")),
                })
        return {
            "level": _int(node.get("level")),
            "pct": _rate(node.get("pct")),
            "improvements": improvements,
        }

    dimensions: Dict[str, Any] = {}
    for key, alias in (
        ("goodsQuality", "goods_quality"),
        ("promotionCapacity", "promotion_capacity"),
        ("serviceQuality", "service_quality"),
        ("userViscosity", "user_viscosity"),
    ):
        dim = _dimension(result.get(key))
        if dim:
            dimensions[alias] = dim

    data = {
        "mall_level": _int(result.get("mallLevel")),
        "mall_score": _num(result.get("score")),
        "cfm_ordr_amt": _num(result.get("cfmOrdrAmt")),
        "dimensions": dimensions,
    }
    if data["mall_level"] is None and data["mall_score"] is None and not dimensions:
        return None
    return data


_PARSERS = {
    "overview": parse_overview,
    "month": parse_month,
    "realtime": parse_realtime,
    "hour": parse_hour,
    "serve_score": parse_serve_score,
    "mall_score": parse_mall_score,
}


async def _fetch_all_in_session(profile_name: str) -> Dict[str, Any]:
    """单次浏览器会话：按 referer 分组打开页面，页内批量 fetch 全部已知接口。"""
    from datetime import timedelta

    from playwright.async_api import async_playwright

    from Channel.pinduoduo.pdd_login import app_dir
    from utils.playwright_env import chromium_launch_args

    def _date_range_payload() -> Dict[str, str]:
        # 与商家后台页面一致：近 7 天窗口，截至昨天（当天数据未出）
        end = datetime.now().date() - timedelta(days=1)
        start = end - timedelta(days=6)
        return {"startDate": start.isoformat(), "endDate": end.isoformat()}

    # referer -> [(key, method, path)]
    groups: Dict[str, List[Tuple[str, str, str]]] = {}
    for key, method, path, referer in SERVICE_DATA_ENDPOINTS:
        groups.setdefault(referer, []).append((key, method, path))

    results: Dict[str, Any] = {}
    playwright = None
    context = None
    try:
        playwright = await async_playwright().start()
        user_data_dir = app_dir / "user_data" / profile_name
        if not user_data_dir.exists():
            raise ServiceDataAPIError("账号浏览器会话不存在，请先重新验证登录")
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir),
            headless=True,
            args=chromium_launch_args(),
            locale="zh-CN",
        )
        page = context.pages[0] if context.pages else await context.new_page()

        for referer, endpoints in groups.items():
            target = f"https://mms.pinduoduo.com{referer}"
            try:
                await page.goto(target, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(800)
            except Exception:
                pass
            if "/login" in (page.url or ""):
                raise ServiceDataAPIError("拼多多登录状态已失效，请重新验证账号")

            for key, method, path in endpoints:
                # desert/stat 的 POST 需要日期窗口，空 body 平台返回 null
                if method.upper() != "GET" and path.startswith("/desert/stat"):
                    body = _date_range_payload()
                else:
                    body = {}
                try:
                    payload = await page.evaluate(
                        """async ({ path, method, body }) => {
                            const opts = {
                              method,
                              credentials: 'include',
                              headers: {
                                'accept': 'application/json, text/plain, */*',
                                'content-type': 'application/json;charset=UTF-8',
                              },
                            };
                            if (method !== 'GET') { opts.body = JSON.stringify(body || {}); }
                            const resp = await fetch(path, opts);
                            try { return await resp.json(); } catch (e) { return null; }
                        }""",
                        {"path": path, "method": method, "body": body},
                    )
                except Exception as exc:
                    logger.warning(f"服务数据接口 {path} fetch 异常: {str(exc)[:120]}")
                    continue
                if isinstance(payload, dict):
                    results[key] = payload
        return results
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass
        if playwright:
            try:
                await playwright.stop()
            except Exception:
                pass


class ServiceDataManager(BaseRequest):
    """从已登录商家会话采集官方「服务数据 / 数据赋能运营」。"""

    def __init__(self, shop_id: str, user_id: str):
        super().__init__(shop_id=shop_id, user_id=user_id)
        self.max_retries = 0

    def _profile_name(self) -> str:
        credentials = self._get_account_credentials()
        if not credentials or not credentials[0]:
            raise ServiceDataAPIError("没有可复用的浏览器登录会话，请先在店铺与账号中重新验证")
        return str(credentials[0])

    def fetch_service_data(self) -> Dict[str, Any]:
        """采集服务数据全量快照；失败抛 ServiceDataAPIError，不返回假数据。"""
        from utils.async_helper import run_async_in_thread

        try:
            raw = run_async_in_thread(_fetch_all_in_session(self._profile_name()), timeout=240.0)
        except ServiceDataAPIError:
            raise
        except Exception as exc:
            raise ServiceDataAPIError(f"服务数据浏览器采集失败：{str(exc)[:200]}") from exc

        parsed: Dict[str, Any] = {}
        errors: List[str] = []
        for key, parser in _PARSERS.items():
            payload = raw.get(key)
            if payload is None:
                errors.append(f"{key}: 未捕获")
                continue
            try:
                value = parser(payload)
            except Exception as exc:
                errors.append(f"{key}: 解析失败 {str(exc)[:80]}")
                continue
            if value in (None, []):
                errors.append(f"{key}: 空结果")
                continue
            parsed[key] = value

        hit_count = len(parsed)
        if hit_count == 0:
            raise ServiceDataAPIError(
                "未能采集到任何官方服务数据（可能登录失效或接口变更）。" + "；".join(errors[:6])
            )

        logger.info(
            f"店铺 {self.shop_id} 服务数据采集命中 {hit_count}/{len(_PARSERS)}: {sorted(parsed.keys())}"
        )
        return {
            "shop_id": str(self.shop_id),
            "overview": parsed.get("overview"),
            "daily": parsed.get("month") or [],
            "realtime": parsed.get("realtime"),
            "hour_dist": parsed.get("hour") or [],
            "serve_score": parsed.get("serve_score"),
            "mall_score": parsed.get("mall_score"),
            "hit_count": hit_count,
            "captured_at": datetime.now(),
        }
