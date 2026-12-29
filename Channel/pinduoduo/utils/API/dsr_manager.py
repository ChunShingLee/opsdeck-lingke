"""拼多多商家后台店铺质量快照只读采集。

覆盖：
- 经典 DSR：描述 / 物流 / 服务
- 扩展官方口径：综合体验星级、成长层级、评价分排名、商品体检分、
  服务体验分、询单转化率、官方 3 分钟人工回复率

无可信字段时失败，绝不返回假分。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from Channel.pinduoduo.utils.base_request import BaseRequest
from utils.logger_loguru import get_logger

logger = get_logger("DsrManager")


class DsrAPIError(RuntimeError):
    """店铺质量/DSR 只读采集失败。"""


# 商家后台高价值页面（只读打开，用于发现接口 / 抽取首页卡片）
DEFAULT_CANDIDATE_PAGES = (
    "/home/",
    "/sycm/goods_quality/pilot",
    "/sycm/goods_quality/level",
    "/sycm/goods_quality/comment",
    "/sycm/goods_quality/help",
    "/mms-chat/overview",
    "/mms-chat/overview/service",
    "/search/good_inspect_v2/inspect_start",
    "/sycm/evaluation/overview",
)

# 已确认的真实接口候选：(method, path, referer_path)
# method: GET / POST
KNOWN_ENDPOINT_CANDIDATES: Tuple[Tuple[str, str, str], ...] = (
    ("POST", "/sydney/api/mallNavigator/queryUpgradeMallNavigatorInfo", "/home/"),
    ("POST", "/rivendell/api/mallLevel/getLevelAndRights", "/sycm/goods_quality/level"),
    ("POST", "/rivendell/api/mallLevel/getEntranceInfo", "/home/"),
    ("POST", "/sydney/api/mallService/getMallServeScoreV2", "/sycm/goods_quality/help"),
    ("GET", "/fission/functions/mms/main-goods-manager", "/home/"),
    ("GET", "/gear/v2/mall/status", "/search/good_inspect_v2/inspect_start"),
    ("GET", "/fission/functions/mms-chat/least-service-score", "/home/"),
    ("POST", "/fission/functions/mms-chat/least-service-score", "/sycm/goods_quality/help"),
    (
        "POST",
        "/genji/api/mallExpressAbnormal/query/queryMallExpressAbnormal",
        "/home/",
    ),
    ("POST", "/sydney/api/customer/querySpecifiedDayServiceQuality", "/mms-chat/overview"),
    ("POST", "/sydney/api/saleQuality/queryMallDsrVOListSpecialDays", "/sycm/goods_quality/comment"),
    ("POST", "/sydney/api/mallScore/queryMallScoreInfo", "/home/"),
    # 兼容旧候选（可能返回 HTML/未知 URL，失败忽略）
    ("POST", "/sydney/api/mallScore/queryMallScore", "/mallScore/index"),
    ("POST", "/sydney/api/mallScore/queryMallDsr", "/mallScore/index"),
)


CLASSIC_SCORE_KEYS = ("description", "logistics", "service")
EXTENDED_NUMERIC_KEYS = (
    "overall_star",
    "goods_health_score",
    "service_experience_score",
    "inquiry_conversion_rate",
    "official_three_min_rate",
)
EXTENDED_TEXT_KEYS = ("growth_level", "evaluation_rank")
ALL_METRIC_KEYS = CLASSIC_SCORE_KEYS + EXTENDED_NUMERIC_KEYS + EXTENDED_TEXT_KEYS

# 官方字段精确别名（规范化后 leaf key -> metric）
EXPLICIT_FIELD_ALIASES: Dict[str, str] = {
    # 综合体验星级
    "mallstartoc": "overall_star",
    "mallstartomms": "overall_star",
    "mallstardesc": "evaluation_rank",  # 已超越80%同行 作为补充文案，若无 rank 时用；下面会特殊处理
    # 成长层级
    "mallcurleveldesclevel": "growth_level",  # nested not leaf; leaf level handled carefully
    "malllevel": "growth_level",
    "malllevel2": "growth_level",
    "curlevel": "growth_level",
    # 商品体检
    "inspectscore": "goods_health_score",
    "healthgoodsnumpercent": "goods_health_score",
    # 服务体验分
    "cstmservscore": "service_experience_score",
    "cstm_serv_score": "service_experience_score",
    "cstm_serv_score_1m": "service_experience_score",
    "cstmservscore1m": "service_experience_score",
    "cstmrservscore": "service_experience_score",
    "cstmr_serv_score": "service_experience_score",
    "cstmr_serv_score_1m": "service_experience_score",
    "cstmrservscore1m": "service_experience_score",
    # 官方 3 分钟
    "manureplyrate3min": "official_three_min_rate",
    "in3minrplyusrrto1d": "official_three_min_rate",
    "aprsin3minrplyusrrto1m": "official_three_min_rate",
    "in3min_rply_usr_rto_1d": "official_three_min_rate",
    "replyrate3min": "official_three_min_rate",
    # 经典评价分（商品维度）
    "avgdescrevscr1m": "description",
    "avgdescrevscr3m": "description",
    "descover50revscr3m": "description",
    "avglgstrevscr1m": "logistics",
    "avglgstrevscr3m": "logistics",
    "descover50lgstrevscr3m": "logistics",
    "avgservrevscr1m": "service",
    "avgservrevscr3m": "service",
    "descover50servrevscr3m": "service",
    # dsr 综合（仅当无 overall_star 时作为星级参考，不当作经典三元）
    "dsr3m": "overall_star",
}


def _text(value: Any, limit: int = 200) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _to_score(value: Any) -> Optional[float]:
    """把平台分数规范为 float；无法解析时返回 None。"""
    if value is None or value is False:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip()
        if not text or text in {"-", "--", "待接入", "暂无", "null", "None", "N/A", "na"}:
            return None
        match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
        if not match:
            return None
        number = float(match.group(0))
    if number > 20 and number <= 100:
        return round(number, 4)
    if number < 0 or number > 100:
        return None
    return round(number, 4)


def _to_rate(value: Any) -> Optional[float]:
    """转化率/回复率：支持 0-1 小数、百分数、带 % 文本。"""
    if value is None or value is False or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if 0 <= number <= 1:
            return round(number * 100.0, 4)
        if 0 <= number <= 100:
            return round(number, 4)
        return None
    text = str(value).strip()
    if not text or text in {"-", "--", "待接入", "暂无", "null", "None"}:
        return None
    has_percent = "%" in text
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None
    number = float(match.group(0))
    if has_percent or number > 1:
        if 0 <= number <= 100:
            return round(number, 4)
        return None
    if 0 <= number <= 1:
        return round(number * 100.0, 4)
    if 0 <= number <= 100:
        return round(number, 4)
    return None


def _to_star(value: Any) -> Optional[float]:
    """综合体验星级：通常 0-5，偶发 0-100 百分制保留。"""
    score = _to_score(value)
    if score is None:
        return None
    if score <= 5.5:
        return round(score, 4)
    if score <= 100:
        return round(score, 4)
    return None


def _to_level_text(value: Any) -> Optional[str]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if float(value).is_integer():
            return str(int(value))
        return str(value)
    text = str(value).strip()
    if not text or text in {"-", "--", "待接入", "暂无", "null", "None"}:
        return None
    return text[:80]


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(key or "").lower())


# key 规范化后的匹配词
_DESC_KEYS = {
    "description", "descriptionscore", "descscore", "descmallscore", "goodsdesc",
    "goodsdescription", "malldescscore", "dscore", "描述", "描述相符",
    "商品描述", "描述分", "商品体验", "qualityscore", "goodsscore",
    "avgdescrevscr1m", "avgdescrevscr3m", "descover50revscr3m",
    "descover50revscr3m", "descscoremall",
}
_LOGISTICS_KEYS = {
    "logistics", "logisticsscore", "logisticsmallscore", "deliveryscore",
    "shippingscore", "mailscore", "expressscore", "lscore", "物流", "物流服务",
    "物流体验", "配送", "配送体验", "发货服务",
    "avglgstrevscr1m", "avglgstrevscr3m", "descover50lgstrevscr3m",
}
_SERVICE_KEYS = {
    "service", "servicescore", "servicemallscore", "customerservice",
    "customerservicescore", "sscore", "服务", "服务态度", "客服服务",
    "售后服务", "服务分",
    "avgservrevscr1m", "avgservrevscr3m", "descover50servrevscr3m",
}
_OVERALL_STAR_KEYS = {
    "overallstar", "overallstars", "starscore", "starrating", "mallstar",
    "experiencescore", "experiencelevelscore", "comprehensivescore",
    "综合体验", "综合体验分", "综合体验星级", "体验星级", "店铺星级",
    "综合星级", "overallscore", "mallscorestar",
    "mallstartoc", "mallstartomms",
}
_GROWTH_KEYS = {
    "growthlevel", "growthlevelname", "mallgrowthlevel", "growthgrade",
    "growthtier", "成长层级", "成长等级", "店铺成长", "成长阶段", "malllevel",
    "malllevel2",
}
_RANK_KEYS = {
    "evaluationrank", "mallrank", "scorerank", "ranktext", "rankdesc",
    "评分排名", "评价分排名", "店铺排名", "排名", "同行排名", "rankpercent",
    "店铺评价分排名",
}
_GOODS_HEALTH_KEYS = {
    "goodshealthscore", "goodscheckscore", "producthealthscore",
    "goodsexaminescore", "itemhealthscore", "商品体检分", "商品体检",
    "体检分", "商品质量分", "goodsqualityscore", "inspectscore",
}
_SERVICE_EXP_KEYS = {
    "serviceexperiencescore", "cstexperiencescore", "servicexp",
    "服务体验分", "服务体验", "客服体验分", "csqualityscore",
    "cstmrservscore", "cstmservscore", "cstmr_serv_score", "cstm_serv_score",
}
_INQUIRY_CONV_KEYS = {
    "inquiryconversion", "inquiryconversionrate", "consultconversion",
    "consultconversionrate", "chatconversionrate", "inquirycrate",
    "询单转化率", "询单转化", "咨询转化率",
}
_OFFICIAL_THREE_MIN_KEYS = {
    "officialthreeminrate", "threeminreplyrate", "manualreply3minrate",
    "cs3minrate", "humanreply3minrate", "replyin3minrate",
    "三分钟人工回复率", "3分钟人工回复率", "官方3分钟回复率",
    "3分钟回复率", "三分钟回复率", "人工3分钟回复率",
    "manureplyrate3min", "in3minrplyusrrto1d", "aprsin3minrplyusrrto1m",
    "replyrate3min", "customerreplyrate3min",
}

# 明确排除、避免误命中的 key
_EXCLUDED_KEYS = {
    "replyrate3minthreshold", "ratio", "count", "hotindex", "mmshotindex",
    "scorerk", "scoreregionrank", "scoredsc", "score",  # score alone often non-DSR
    "level",  # too generic alone — handled with parent path
    "rightsnum", "curlevelstatus", "gmv", "restgmv",
}


def _walk(node: Any, path: str = "") -> Iterable[Tuple[str, Any]]:
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}" if path else str(key)
            yield child, value
            yield from _walk(value, child)
    elif isinstance(node, list):
        for index, value in enumerate(node[:50]):
            child = f"{path}[{index}]"
            yield child, value
            yield from _walk(value, child)


def _is_noise_metric_leaf(key: str, path: str = "") -> bool:
    """过滤排名/状态/变更/警告等噪声字段，避免覆盖真实评分。"""
    path_l = (path or "").lower()
    # 嵌套权益文案、按钮描述等
    if any(tok in path_l for tok in ("mallcurrights", "alllevelmallcurrights", "btn", "iconurl", "hotproblems")):
        return True
    if any(tok in path_l for tok in ("gmvrangelist", "gmvrange")) and key == "level":
        return True
    noise_suffixes = (
        "change", "warning", "warningstatus", "status", "next", "nextpct",
        "ppr", "ppr1w", "ppr1m", "desc", "rkdesc", "standard", "regionrank",
    )
    if key.endswith(noise_suffixes) or any(key.endswith(s) for s in ("4p5standard", "5standard")):
        return True
    # rank 字段本身不是分数（评价分排名由 DOM/专用 rank 文案承载）
    if key.endswith("rank") or key.endswith("rk") or key.endswith("rank1m") or key.endswith("rank1d"):
        return True
    if "rank" in key and key not in _RANK_KEYS and "percent" not in key:
        # in3min...rank / cstmr_serv_rank 等
        if not any(x in key for x in ("evaluationrank", "scorerank", "mallrank", "ranktext", "rankpercent")):
            return True
    # mallStarTommsChange / mallStarTommsNext
    if "mallstar" in key and any(x in key for x in ("change", "next", "desc", "pct")):
        return True
    # bare rights description field
    if key == "desc" and ("right" in path_l or "title" in path_l):
        return True
    return False


def _match_metric(key: str, *, path: str = "") -> Optional[str]:
    """按更具体的扩展字段优先匹配，避免服务体验误落到经典服务分。"""
    if _is_noise_metric_leaf(key, path):
        return None

    if key in _EXCLUDED_KEYS and key not in {
        "inspectscore", "mallstartoc", "mallstartomms", "manureplyrate3min",
        "cstmrservscore", "cstmservscore",
    }:
        # special: gear result.score is goods health when path contains gear/status or score==inspect context
        if key == "score" and (
            "gear" in path.lower()
            or "inspect" in path.lower()
            or path.endswith(".score")
            and "mall/status" in path.lower()
        ):
            return "goods_health_score"
        if key == "level" and (
            ("mallcurleveldesc" in path.lower() and "gmvrange" not in path.lower())
            or path.lower().endswith("result.level")
            or "getentranceinfo" in path.lower()
            or ("getlevelandrights" in path.lower() and "gmvrange" not in path.lower())
            or key in {"malllevel", "malllevel2"}
        ):
            return "growth_level"
        if key != "score":
            return None
        return None

    # explicit alias first
    if key in EXPLICIT_FIELD_ALIASES:
        metric = EXPLICIT_FIELD_ALIASES[key]
        # mallStarDesc 是文案不是评价分排名数字
        if key == "mallstardesc":
            return None
        # 仅接受真实分数字段，不接受 *Rank/*Change
        if _is_noise_metric_leaf(key, path):
            return None
        return metric

    if key in _OVERALL_STAR_KEYS or ("综合" in key and ("星" in key or "体验" in key)) or (
        "star" in key and ("score" in key or "mall" in key or "toc" in key or "tomms" in key)
    ):
        return "overall_star"
    if key in _GROWTH_KEYS or "成长" in key:
        return "growth_level"
    if key in _RANK_KEYS or ("排名" in key and ("评价" in key or "评分" in key or "店铺" in key or key.endswith("排名"))):
        return "evaluation_rank"
    if key in _GOODS_HEALTH_KEYS or ("体检" in key and ("商品" in key or "分" in key)) or "goodshealth" in key or key == "inspectscore":
        return "goods_health_score"
    if key in _SERVICE_EXP_KEYS or key in {"服务体验", "服务体验分"} or ("服务体验" in key) or "cstmrserv" in key or "cstmr_serv" in key or "cstmserv" in key:
        return "service_experience_score"
    if key in _INQUIRY_CONV_KEYS or ("转化" in key and ("询" in key or "咨询" in key or "conversation" in key or "consult" in key)):
        return "inquiry_conversion_rate"
    if key in _OFFICIAL_THREE_MIN_KEYS or (
        ("3分钟" in key or "三分钟" in key or "3min" in key or "threemin" in key or "in3min" in key)
        and ("回复" in key or "reply" in key or "rply" in key or "rate" in key or "rto" in key)
    ):
        return "official_three_min_rate"
    if key in _DESC_KEYS or ("desc" in key and "score" in key) or key.endswith("描述") or "描述相符" in key:
        return "description"
    if key in _LOGISTICS_KEYS or ("logistic" in key and "score" in key) or ("lgst" in key and "scr" in key) or "物流" in key:
        return "logistics"
    if key in _SERVICE_KEYS or ("service" in key and "score" in key) or key in {"服务", "服务态度", "服务分"}:
        return "service"
    return None


def _coerce_metric(metric: str, value: Any) -> Optional[Any]:
    if metric in {"growth_level", "evaluation_rank"}:
        return _to_level_text(value)
    if metric == "overall_star":
        return _to_star(value)
    if metric in {"inquiry_conversion_rate", "official_three_min_rate"}:
        return _to_rate(value)
    if metric == "goods_health_score":
        # health_goods_num_percent like "100.00" is OK; score 100 OK
        return _to_score(value)
    return _to_score(value)


def _prefer_metric_value(metric: str, current: Any, new: Any, *, new_path: str = "") -> bool:
    """是否用 new 覆盖 current。"""
    if new is None:
        return False
    if current is None:
        return True
    # 官方 3 分钟：优先 genji/customer 真值；拒绝 rank/月累计次优先
    if metric == "official_three_min_rate":
        path_l = new_path.lower().replace("_", "")
        if "rank" in path_l or path_l.endswith("rk"):
            return False
        preferred_markers = (
            "customerreplyrate3min",
            "querymallexpressabnormal",
            "in3minrplyusrrto1d",
            "queryspecifieddayservicequality",
            "manureplyrate3min",
        )
        # exact-ish daily rate preferred over monthly aprsIn3min...
        if any(m in path_l for m in preferred_markers) and "rank" not in path_l:
            return True
        if "aprsin3min" in path_l:
            return False
        return False
    # overall star: prefer mallStarToc/Tomms over dsr3m / change
    if metric == "overall_star":
        path_l = new_path.lower()
        if any(x in path_l for x in ("change", "next", "warning", "status")):
            return False
        if "mallstartoc" in path_l or "mallstartomms" in path_l or path_l.endswith("mallstartoc") or path_l.endswith("mallstartomms"):
            return True
        if "mallstar" in path_l and "change" not in path_l and "next" not in path_l:
            return True
        if "dsr3m" in path_l:
            return False
        try:
            return abs(float(new) - float(current)) > 0.0001 and float(new) <= 5.5
        except Exception:
            return False
    # growth level: prefer mallCurLevelDesc.level（非 gmvrangeList）
    if metric == "growth_level":
        path_l = new_path.lower()
        if "gmvrange" in path_l:
            return False
        if "mallcurleveldesc.level" in path_l or path_l.endswith("mallcurleveldesc.level"):
            return True
        if path_l.endswith(".level") and "range" not in path_l:
            return True
        return False
    # goods health: prefer inspectScore / gear score 100-ish
    if metric == "goods_health_score":
        path_l = new_path.lower()
        if "inspectscore" in path_l or "gear" in path_l:
            return True
        return False
    # service experience: prefer cstmrServScore / cstmr_serv_score 真值
    if metric == "service_experience_score":
        path_l = new_path.lower()
        if any(x in path_l for x in ("rank", "warning", "status", "ppr")):
            return False
        if "cstmrservscore" in path_l.replace("_", "") or "cstmservscore" in path_l.replace("_", ""):
            return True
        if path_l.endswith("cstmr_serv_score") or path_l.endswith("cstm_serv_score"):
            return True
        return False
    return False


def extract_dsr_scores(payload: Any) -> Dict[str, Any]:
    """从任意 JSON 中启发式提取经典 DSR + 扩展质量指标。"""
    metrics: Dict[str, Any] = {key: None for key in ALL_METRIC_KEYS}
    field_map: Dict[str, str] = {}
    extra_metrics: Dict[str, Any] = {}

    # 特殊结构：genji serviceStatusList
    if isinstance(payload, dict):
        result = payload.get("result") if isinstance(payload.get("result"), dict) else payload
        status_list = None
        if isinstance(result, dict):
            status_list = result.get("serviceStatusList")
        if isinstance(status_list, list):
            for item in status_list:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("serviceName") or "")
                if name in {"customer_reply_rate_3min", "customer_reply_rate"}:
                    rate = _to_rate(item.get("ratio"))
                    if rate is not None:
                        metrics["official_three_min_rate"] = rate
                        field_map["official_three_min_rate"] = f"serviceStatusList.{name}.ratio"

        # mallCurLevelDesc.level
        if isinstance(result, dict):
            cur = result.get("mallCurLevelDesc")
            if isinstance(cur, dict) and cur.get("level") is not None:
                level = _to_level_text(cur.get("level"))
                if level is not None:
                    metrics["growth_level"] = level
                    field_map["growth_level"] = "result.mallCurLevelDesc.level"
            if result.get("level") is not None and metrics.get("growth_level") is None:
                # getEntranceInfo.result.level
                level = _to_level_text(result.get("level"))
                if level is not None:
                    metrics["growth_level"] = level
                    field_map["growth_level"] = "result.level"

            # inspect
            exam = result.get("exam")
            if isinstance(exam, dict):
                latest = exam.get("latestTask")
                if isinstance(latest, dict) and latest.get("inspectScore") is not None:
                    score = _to_score(latest.get("inspectScore"))
                    if score is not None:
                        metrics["goods_health_score"] = score
                        field_map["goods_health_score"] = "result.exam.latestTask.inspectScore"

            if result.get("score") is not None and (
                "has_ever_inspected" in result or "is_today_inspected" in result or "inspect_time" in result
            ):
                score = _to_score(result.get("score"))
                if score is not None:
                    metrics["goods_health_score"] = score
                    field_map["goods_health_score"] = "result.score"

            # serve score v2
            if result.get("cstmrServScore") is not None:
                score = _to_score(result.get("cstmrServScore"))
                if score is not None:
                    metrics["service_experience_score"] = score
                    field_map["service_experience_score"] = "result.cstmrServScore"

            least = result.get("leastScoreInfo")
            if isinstance(least, list) and least:
                row = least[0] if isinstance(least[0], dict) else None
                if row:
                    if row.get("cstmr_serv_score") is not None:
                        score = _to_score(row.get("cstmr_serv_score"))
                        if score is not None:
                            metrics["service_experience_score"] = score
                            field_map["service_experience_score"] = "result.leastScoreInfo[0].cstmr_serv_score"
                    if row.get("in3min_rply_usr_rto_1d") is not None:
                        rate = _to_rate(row.get("in3min_rply_usr_rto_1d"))
                        if rate is not None and metrics.get("official_three_min_rate") is None:
                            metrics["official_three_min_rate"] = rate
                            field_map["official_three_min_rate"] = "result.leastScoreInfo[0].in3min_rply_usr_rto_1d"
                    if row.get("mall_level") is not None and metrics.get("growth_level") is None:
                        level = _to_level_text(row.get("mall_level"))
                        if level is not None:
                            metrics["growth_level"] = level
                            field_map["growth_level"] = "result.leastScoreInfo[0].mall_level"

            # navigator stars
            if result.get("mallStarToc") is not None or result.get("mallStarTomms") is not None:
                star = _to_star(result.get("mallStarToc") if result.get("mallStarToc") is not None else result.get("mallStarTomms"))
                if star is not None:
                    metrics["overall_star"] = star
                    field_map["overall_star"] = "result.mallStarToc" if result.get("mallStarToc") is not None else "result.mallStarTomms"


            # customer day quality
            trend = result.get("customerServiceTrendVO")
            if isinstance(trend, dict):
                for k in ("in3minRplyUsrRto1d", "rplyUsrRto5min1d"):
                    if trend.get(k) is not None:
                        rate = _to_rate(trend.get(k))
                        if rate is not None:
                            if metrics.get("official_three_min_rate") is None or k == "in3minRplyUsrRto1d":
                                metrics["official_three_min_rate"] = rate
                                field_map["official_three_min_rate"] = f"result.customerServiceTrendVO.{k}"
                        if k == "in3minRplyUsrRto1d":
                            break

            # classic dsr list special days — take latest non-null
            if isinstance(payload.get("result"), list):
                rows = payload.get("result") or []
                if rows and isinstance(rows[-1], dict):
                    last = rows[-1]
                    mapping = {
                        "description": ["descOver50RevScr3m", "avgDescRevScr1m", "avgDescRevScr3m"],
                        "logistics": ["descOver50LgstRevScr3m", "avgLgstRevScr1m", "avgLgstRevScr3m"],
                        "service": ["descOver50ServRevScr3m", "avgServRevScr1m", "avgServRevScr3m"],
                    }
                    for metric, keys in mapping.items():
                        if metrics.get(metric) is not None:
                            continue
                        for rk in keys:
                            if last.get(rk) is not None:
                                score = _to_score(last.get(rk))
                                if score is not None:
                                    metrics[metric] = score
                                    field_map[metric] = f"result[-1].{rk}"
                                    break

    for path, value in _walk(payload):
        leaf = path.rsplit(".", 1)[-1]
        leaf = leaf.split("[", 1)[0]
        key = _norm_key(leaf)
        if not key:
            continue
        metric = _match_metric(key, path=path)
        if metric is None:
            # 兜底：明显的 score/rate 数值进 extra，便于真实验收后补映射
            if ("score" in key or "rate" in key or key.endswith("分") or key.endswith("率")) and not isinstance(value, (dict, list)):
                coerced = _to_score(value)
                if coerced is not None and key not in extra_metrics and len(extra_metrics) < 40:
                    extra_metrics[key] = coerced
            continue
        coerced = _coerce_metric(metric, value)
        if coerced is None:
            continue
        if metrics.get(metric) is None or _prefer_metric_value(metric, metrics.get(metric), coerced, new_path=path):
            # 避免用 dsr3m 覆盖 mallStar
            if metric == "overall_star" and metrics.get(metric) is not None and "dsr3m" in path.lower() and "mallstar" not in path.lower():
                continue
            # 拒绝 rank/change/warning 类路径
            path_l = path.lower()
            if any(tok in path_l for tok in (".rank", "_rank", "warning", "change", "gmvrange", "mallcurrights")):
                if metric != "evaluation_rank":
                    continue
            # 避免 desert 区间 3 分钟覆盖官方首页口径
            if metric == "official_three_min_rate" and metrics.get(metric) is not None:
                if "rank" in path_l:
                    continue
                if "desert" in path_l or "mallmonth" in path_l:
                    continue
                # 已有 genji/serviceStatus 真值则不让月累计覆盖
                prev = (field_map.get(metric) or "").lower()
                if "servicestatus" in prev or "customer_reply_rate_3min" in prev:
                    if "aprsin3min" in path_l.replace("_", ""):
                        continue
            if metric == "overall_star" and any(x in path_l for x in ("change", "next")):
                continue
            if metric == "service_experience_score" and any(x in path_l for x in ("rank", "warning", "status")):
                continue
            if metric == "growth_level" and "gmvrange" in path_l:
                continue
            metrics[metric] = coerced
            field_map[metric] = path

    # 二次：同一对象内同时含 desc/logistics/service 的结构
    if any(metrics[k] is None for k in CLASSIC_SCORE_KEYS):
        for path, value in _walk(payload):
            if not isinstance(value, dict):
                continue
            local: Dict[str, Optional[float]] = {k: None for k in CLASSIC_SCORE_KEYS}
            local_map: Dict[str, str] = {}
            for raw_key, item in value.items():
                nk = _norm_key(raw_key)
                metric = _match_metric(nk, path=f"{path}.{raw_key}")
                if metric not in CLASSIC_SCORE_KEYS:
                    continue
                score = _to_score(item)
                if score is None:
                    continue
                local[metric] = score
                local_map[metric] = f"{path}.{raw_key}"
            hits = sum(1 for v in local.values() if v is not None)
            if hits >= 2:
                for metric in CLASSIC_SCORE_KEYS:
                    if metrics[metric] is None and local[metric] is not None:
                        metrics[metric] = local[metric]
                        field_map[metric] = local_map[metric]
                break

    hit_count = sum(1 for key in ALL_METRIC_KEYS if metrics.get(key) is not None)
    result = {
        **metrics,
        "field_map": field_map,
        "extra_metrics": extra_metrics,
        "hit_count": hit_count,
    }
    return result


# 首页 DOM 卡片文案解析（评价分排名 / 询单转化率等可能仅有卡片）
_DOM_METRIC_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("overall_star", re.compile(r"综合体验星级\s*([0-9]+(?:\.[0-9]+)?)\s*星?")),
    ("growth_level", re.compile(r"成长层级\s*([0-9]+)\s*级?")),
    ("evaluation_rank", re.compile(r"店铺评价分排名\s*([0-9]+(?:\.[0-9]+)?)\s*%")),
    ("goods_health_score", re.compile(r"商品体检分\s*([0-9]+(?:\.[0-9]+)?)\s*分?")),
    ("service_experience_score", re.compile(r"服务体验分\s*([0-9]+(?:\.[0-9]+)?)\s*分?")),
    ("inquiry_conversion_rate", re.compile(r"询单转化率\s*([0-9]+(?:\.[0-9]+)?)\s*%")),
    ("official_three_min_rate", re.compile(r"3\s*分钟人工回复率\s*([0-9]+(?:\.[0-9]+)?)\s*%")),
)


def extract_metrics_from_dom_text(text: str) -> Dict[str, Any]:
    """从商家后台首页可见文案提取质量卡片指标。"""
    metrics: Dict[str, Any] = {key: None for key in ALL_METRIC_KEYS}
    field_map: Dict[str, str] = {}
    blob = re.sub(r"\s+", " ", str(text or "")).strip()
    if not blob:
        return {**metrics, "field_map": field_map, "extra_metrics": {}, "hit_count": 0}

    for metric, pattern in _DOM_METRIC_PATTERNS:
        match = pattern.search(blob)
        if not match:
            continue
        raw = match.group(1)
        if metric == "evaluation_rank":
            metrics[metric] = f"{raw}%"
            field_map[metric] = f"dom:{metric}"
            continue
        if metric == "growth_level":
            metrics[metric] = str(int(float(raw))) if re.fullmatch(r"[0-9]+(?:\.0+)?", raw) else raw
            field_map[metric] = f"dom:{metric}"
            continue
        coerced = _coerce_metric(metric, raw if metric not in {"inquiry_conversion_rate", "official_three_min_rate"} else f"{raw}%")
        if coerced is None:
            continue
        metrics[metric] = coerced
        field_map[metric] = f"dom:{metric}"

    hit_count = sum(1 for key in ALL_METRIC_KEYS if metrics.get(key) is not None)
    return {
        **metrics,
        "field_map": field_map,
        "extra_metrics": {},
        "hit_count": hit_count,
    }


def merge_metric_extractions(parts: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """合并多个 payload/DOM 提取结果，部分命中允许。"""
    metrics: Dict[str, Any] = {key: None for key in ALL_METRIC_KEYS}
    field_map: Dict[str, str] = {}
    extra_metrics: Dict[str, Any] = {}
    sources: List[str] = []

    for part in parts:
        if not isinstance(part, dict):
            continue
        src = part.get("_source_path") or part.get("endpoint_path") or ""
        if src:
            sources.append(str(src)[:200])
        for key in ALL_METRIC_KEYS:
            value = part.get(key)
            if value is None:
                continue
            path = ""
            fmap = part.get("field_map") if isinstance(part.get("field_map"), dict) else {}
            path = str(fmap.get(key) or src or "")
            path_l = str(path or "").lower()
            if key in {"evaluation_rank", "inquiry_conversion_rate", "official_three_min_rate", "overall_star", "growth_level", "goods_health_score", "service_experience_score"}:
                cur_path = (field_map.get(key) or "").lower()
                # 评价分排名 / 询单转化：严格以首页 DOM 为准
                if key in {"evaluation_rank", "inquiry_conversion_rate"}:
                    if path_l.startswith("dom:"):
                        metrics[key] = value
                        field_map[key] = path
                        continue
                    if metrics.get(key) is not None and cur_path.startswith("dom:"):
                        continue
                # 其余指标：DOM 可填空；API 精确值可在接近 DOM 时 refinement
                elif path_l.startswith("dom:") and metrics.get(key) is None:
                    metrics[key] = value
                    field_map[key] = path
                    continue
                elif metrics.get(key) is not None and cur_path.startswith("dom:") and not path_l.startswith("dom:"):
                    try:
                        if key in {"service_experience_score", "overall_star", "goods_health_score", "official_three_min_rate"}:
                            if abs(float(value) - float(metrics[key])) <= 0.15:
                                metrics[key] = value
                                field_map[key] = path
                                continue
                    except Exception:
                        pass
                    if key in {"evaluation_rank", "inquiry_conversion_rate"}:
                        continue
            if metrics.get(key) is None or _prefer_metric_value(key, metrics.get(key), value, new_path=path):
                metrics[key] = value
                if path:
                    field_map[key] = path
        extras = part.get("extra_metrics") if isinstance(part.get("extra_metrics"), dict) else {}
        for ek, ev in extras.items():
            if ek not in extra_metrics and len(extra_metrics) < 50:
                extra_metrics[ek] = ev

    hit_count = sum(1 for key in ALL_METRIC_KEYS if metrics.get(key) is not None)
    return {
        **metrics,
        "field_map": field_map,
        "extra_metrics": extra_metrics,
        "hit_count": hit_count,
        "merged_sources": sources[:20],
    }


def sanitize_source_payload(
    *,
    endpoint_path: Optional[str],
    referer_path: Optional[str],
    field_map: Dict[str, str],
    scores: Dict[str, Any],
    discovery: bool,
    extra_metrics: Optional[Dict[str, Any]] = None,
) -> str:
    """仅保留非敏感元数据与分数，永不写入 cookie/token。"""
    payload = {
        "endpoint_path": endpoint_path,
        "referer_path": referer_path,
        "field_map": field_map,
        "scores": {key: scores.get(key) for key in ALL_METRIC_KEYS},
        "extra_metrics": extra_metrics or {},
        "discovery": bool(discovery),
        "captured_at": datetime.now().isoformat(timespec="seconds"),
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def metric_hit_count(scores: Dict[str, Any]) -> int:
    return sum(1 for key in ALL_METRIC_KEYS if scores.get(key) is not None)


class DsrManager(BaseRequest):
    """从已登录商家会话采集经典 DSR + 扩展店铺质量指标。"""

    BASE = "https://mms.pinduoduo.com"

    def __init__(
        self,
        shop_id: str,
        user_id: str,
        cookies=None,
        *,
        prefer_browser: bool = True,
        candidate_pages: Optional[Iterable[str]] = None,
    ):
        super().__init__(shop_id=shop_id, user_id=user_id)
        self.prefer_browser = bool(prefer_browser)
        self.max_retries = 0
        self.candidate_pages = tuple(candidate_pages or DEFAULT_CANDIDATE_PAGES)
        if cookies:
            self.update_cookies(cookies)

    def _profile_name(self) -> str:
        credentials = self._get_account_credentials()
        if not credentials or not credentials[0]:
            raise DsrAPIError("没有可复用的浏览器登录会话，请先在店铺与账号中重新验证")
        return str(credentials[0])

    def _browser_known_endpoint(self, path: str, referer_path: str, method: str = "POST") -> Dict[str, Any]:
        from Channel.pinduoduo.pdd_login import capture_merchant_api_response, fetch_merchant_api_in_session
        from utils.async_helper import run_async_in_thread

        try:
            return run_async_in_thread(
                fetch_merchant_api_in_session(
                    self._profile_name(),
                    path,
                    referer_path,
                    method=method,
                    request_payload={} if method.upper() == "POST" else None,
                ),
                timeout=75.0,
            )
        except Exception:
            # fallback: intercept page navigation traffic
            try:
                return run_async_in_thread(
                    capture_merchant_api_response(
                        self._profile_name(),
                        path,
                        referer_path,
                        request_payload={} if method.upper() == "POST" else None,
                    ),
                    timeout=75.0,
                )
            except Exception as exc:
                raise DsrAPIError(f"{path} 浏览器只读采集失败：{str(exc)[:200]}") from exc

    def _collect_quality_pages(self, page_paths: Iterable[str]) -> List[Dict[str, Any]]:
        """单次浏览器会话打开多个候选页面，收集 JSON 响应与首页 DOM 指标。"""
        from Channel.pinduoduo.pdd_login import collect_merchant_quality_snapshot
        from utils.async_helper import run_async_in_thread

        paths = [str(x) for x in page_paths if str(x).startswith("/")]
        if not paths:
            return []
        try:
            # 首页优先；限制页数与主动 fetch，避免 Chromium 会话过重
            prioritized = []
            for p in paths:
                if p not in prioritized:
                    prioritized.append(p)
            if "/home/" in prioritized:
                prioritized = ["/home/"] + [p for p in prioritized if p != "/home/"]
            prioritized = prioritized[:6]
            rows = run_async_in_thread(
                collect_merchant_quality_snapshot(
                    self._profile_name(),
                    prioritized,
                    timeout_ms=30000,
                    settle_ms=2000,
                    max_responses=60,
                    known_endpoints=list(KNOWN_ENDPOINT_CANDIDATES[:8]),
                    extract_dom_metrics=True,
                ),
                timeout=180.0,
            )
        except Exception as exc:
            raise DsrAPIError(f"页面发现失败：{str(exc)[:200]}") from exc
        return rows if isinstance(rows, list) else []

    def _collect_page_json(self, referer_path: str) -> List[Dict[str, Any]]:
        from Channel.pinduoduo.pdd_login import collect_merchant_json_responses
        from utils.async_helper import run_async_in_thread

        try:
            rows = run_async_in_thread(
                collect_merchant_json_responses(
                    self._profile_name(),
                    referer_path,
                    max_responses=40,
                ),
                timeout=90.0,
            )
        except Exception as exc:
            raise DsrAPIError(f"{referer_path} 页面发现失败：{str(exc)[:200]}") from exc
        return rows if isinstance(rows, list) else []

    def _cookie_request(self, method: str, path: str, referer_path: str) -> Dict[str, Any]:
        headers = {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json;charset=UTF-8",
            "origin": self.BASE,
            "referer": f"{self.BASE}{referer_path}",
        }
        anti = self.cookies.get("anti_content") or self.cookies.get("anti-content")
        if anti:
            headers["anti-content"] = str(anti)
        url = f"{self.BASE}{path}"
        if method.upper() == "GET":
            response = self.get(url, headers=headers)
        else:
            response = self.post(url, json_data={}, headers=headers)
        if not isinstance(response, dict):
            raise DsrAPIError(f"{path} 未返回 JSON")
        return response

    def _cookie_post(self, path: str, referer_path: str) -> Dict[str, Any]:
        return self._cookie_request("POST", path, referer_path)

    def _score_from_payload(
        self,
        payload: Any,
        *,
        endpoint_path: Optional[str],
        referer_path: Optional[str],
        discovery: bool,
        source: str,
    ) -> Optional[Dict[str, Any]]:
        extracted = extract_dsr_scores(payload)
        if int(extracted.get("hit_count") or 0) < 1:
            return None
        scores = {key: extracted.get(key) for key in ALL_METRIC_KEYS}
        return {
            "shop_id": str(self.shop_id),
            **scores,
            "extra_metrics": extracted.get("extra_metrics") or {},
            "source": source,
            "endpoint_path": endpoint_path,
            "referer_path": referer_path,
            "field_map": extracted.get("field_map") or {},
            "hit_count": extracted.get("hit_count") or 0,
            "source_payload": sanitize_source_payload(
                endpoint_path=endpoint_path,
                referer_path=referer_path,
                field_map=extracted.get("field_map") or {},
                scores=scores,
                discovery=discovery,
                extra_metrics=extracted.get("extra_metrics") or {},
            ),
            "captured_at": datetime.now(),
        }

    def _score_from_merged(self, merged: Dict[str, Any], *, source: str) -> Optional[Dict[str, Any]]:
        if int(merged.get("hit_count") or 0) < 1:
            return None
        scores = {key: merged.get(key) for key in ALL_METRIC_KEYS}
        endpoint_path = ",".join(merged.get("merged_sources") or [])[:300] or "merged"
        return {
            "shop_id": str(self.shop_id),
            **scores,
            "extra_metrics": merged.get("extra_metrics") or {},
            "source": source,
            "endpoint_path": endpoint_path,
            "referer_path": "/home/",
            "field_map": merged.get("field_map") or {},
            "hit_count": merged.get("hit_count") or 0,
            "source_payload": sanitize_source_payload(
                endpoint_path=endpoint_path,
                referer_path="/home/",
                field_map=merged.get("field_map") or {},
                scores=scores,
                discovery=True,
                extra_metrics=merged.get("extra_metrics") or {},
            ),
            "captured_at": datetime.now(),
        }

    def fetch_dsr(self) -> Dict[str, Any]:
        """采集当前店铺质量快照；失败抛 DsrAPIError，不返回假分。

        策略：
        1) cookie 快速打已知 endpoint（失败不阻塞）
        2) 再单次 Playwright 会话：候选页发现 + 主动 fetch 已知接口 + 首页 DOM
        3) 多源合并，部分命中允许，全空失败
        """
        errors: List[str] = []
        parts: List[Dict[str, Any]] = []

        # 1) cookie 已知 endpoint（快）
        for method, path, referer in KNOWN_ENDPOINT_CANDIDATES:
            try:
                payload = self._cookie_request(method, path, referer)
                extracted = extract_dsr_scores(payload)
                if int(extracted.get("hit_count") or 0) >= 1:
                    extracted = dict(extracted)
                    extracted["_source_path"] = path
                    parts.append(extracted)
                    logger.info(
                        f"店铺 {self.shop_id} cookie 命中 {path} hits={extracted.get('hit_count')}"
                    )
            except Exception as exc:
                errors.append(f"{path}: {str(exc)[:120]}")

        cookie_merged = merge_metric_extractions(parts) if parts else None
        # cookie-only 足够完整时才早退；prefer_browser 时仍走首页 DOM（评价排名/询单转化）
        if (
            not self.prefer_browser
            and cookie_merged
            and int(cookie_merged.get("hit_count") or 0) >= 5
        ):
            scored = self._score_from_merged(cookie_merged, source="pdd_mms_cookie")
            if scored:
                return scored

        # 2) 浏览器：单会话多页 + 主动 fetch + DOM
        if self.prefer_browser or not parts:
            page_paths: List[str] = []
            seen = set()
            for _method, _path, referer in KNOWN_ENDPOINT_CANDIDATES:
                if referer not in seen:
                    seen.add(referer)
                    page_paths.append(referer)
            for referer in self.candidate_pages:
                if referer not in seen:
                    seen.add(referer)
                    page_paths.append(referer)
            page_paths = page_paths[:10]
            try:
                responses = self._collect_quality_pages(page_paths)
                logger.info(
                    f"店铺 {self.shop_id} 页面发现捕获 {len(responses)} 条 pages={len(page_paths)}"
                )
                for item in responses:
                    if not isinstance(item, dict):
                        continue
                    # DOM metrics row
                    if item.get("kind") == "dom_metrics" and isinstance(item.get("metrics"), dict):
                        dom = dict(item["metrics"])
                        dom["_source_path"] = item.get("path") or "dom:/home/"
                        parts.append(dom)
                        continue
                    payload = item.get("payload")
                    path = _text(item.get("path"), 300) or None
                    if path and path.startswith("http"):
                        path = urlparse(path).path
                    if payload is None:
                        continue
                    extracted = extract_dsr_scores(payload)
                    if int(extracted.get("hit_count") or 0) < 1:
                        continue
                    extracted = dict(extracted)
                    extracted["_source_path"] = path or item.get("url") or "discovered"
                    parts.append(extracted)
            except Exception as exc:
                errors.append(f"browser_discovery: {str(exc)[:160]}")

        merged = merge_metric_extractions(parts) if parts else None
        if merged and int(merged.get("hit_count") or 0) >= 1:
            source = "pdd_mms_discovered" if self.prefer_browser else "pdd_mms_cookie"
            scored = self._score_from_merged(merged, source=source)
            if scored:
                logger.info(
                    f"店铺 {self.shop_id} 质量快照命中 hits={scored.get('hit_count')} "
                    f"source={scored.get('source')} fields={scored.get('field_map')}"
                )
                return scored

        detail = "；".join(errors[:6]) if errors else "未在商家后台页面捕获到评分字段"
        raise DsrAPIError(
            f"未能采集店铺 {self.shop_id} 的质量快照（经典 DSR/扩展评分）。{detail}"
        )
