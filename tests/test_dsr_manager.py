import json
import unittest
from unittest.mock import patch

from Channel.pinduoduo.utils.API.dsr_manager import (
    DsrAPIError,
    DsrManager,
    extract_dsr_scores,
    extract_metrics_from_dom_text,
    merge_metric_extractions,
    sanitize_source_payload,
)


class ExtractDsrScoresTests(unittest.TestCase):
    def test_extracts_classic_triple(self):
        payload = {
            "result": {
                "descriptionScore": 4.8,
                "logisticsScore": 4.7,
                "serviceScore": 4.9,
            }
        }
        scores = extract_dsr_scores(payload)
        self.assertEqual(4.8, scores["description"])
        self.assertEqual(4.7, scores["logistics"])
        self.assertEqual(4.9, scores["service"])
        self.assertEqual(3, scores["hit_count"])

    def test_extracts_extended_quality_metrics(self):
        payload = {
            "data": {
                "综合体验星级": "4.6",
                "成长层级": "L4",
                "评价分排名": "前20%",
                "商品体检分": 88.5,
                "服务体验分": 4.7,
                "询单转化率": "32.5%",
                "三分钟人工回复率": 0.92,
                "descriptionScore": 4.8,
                "logisticsScore": 4.7,
                "serviceScore": 4.9,
                "miscOtherScore": 3.1,
            }
        }
        scores = extract_dsr_scores(payload)
        self.assertEqual(4.6, scores["overall_star"])
        self.assertEqual("L4", scores["growth_level"])
        self.assertEqual("前20%", scores["evaluation_rank"])
        self.assertEqual(88.5, scores["goods_health_score"])
        self.assertEqual(4.7, scores["service_experience_score"])
        self.assertEqual(32.5, scores["inquiry_conversion_rate"])
        self.assertEqual(92.0, scores["official_three_min_rate"])
        self.assertEqual(4.8, scores["description"])
        self.assertGreaterEqual(scores["hit_count"], 10)
        self.assertIn("miscotherscore", scores["extra_metrics"])

    def test_service_experience_not_confused_with_classic_service(self):
        scores = extract_dsr_scores({"服务体验分": "4.55", "serviceScore": "4.20"})
        self.assertEqual(4.55, scores["service_experience_score"])
        self.assertEqual(4.2, scores["service"])

    def test_extended_only_partial_hit_is_allowed(self):
        scores = extract_dsr_scores({"成长层级": "黄金", "询单转化率": "0.18"})
        self.assertEqual("黄金", scores["growth_level"])
        self.assertEqual(18.0, scores["inquiry_conversion_rate"])
        self.assertEqual(2, scores["hit_count"])
        self.assertIsNone(scores["description"])

    def test_empty_payload_has_zero_hits(self):
        scores = extract_dsr_scores({"ok": True, "message": "no scores"})
        self.assertIsNone(scores["description"])
        self.assertIsNone(scores["logistics"])
        self.assertIsNone(scores["service"])
        self.assertIsNone(scores["overall_star"])
        self.assertEqual(0, scores["hit_count"])

    def test_ignores_non_numeric_placeholders(self):
        payload = {
            "descriptionScore": "待接入",
            "logisticsScore": "--",
            "serviceScore": None,
            "综合体验星级": "暂无",
        }
        scores = extract_dsr_scores(payload)
        self.assertEqual(0, scores["hit_count"])

    def test_partial_hit_is_allowed(self):
        scores = extract_dsr_scores({"serviceScore": 4.5})
        self.assertEqual(1, scores["hit_count"])
        self.assertEqual(4.5, scores["service"])
        self.assertIsNone(scores["description"])

    def test_real_navigator_payload(self):
        payload = {
            "success": True,
            "result": {
                "mallId": 971245842,
                "mallStarToc": 5,
                "mallStarTomms": 5,
                "mallStarDesc": "已超越80%同行",
                "dsr3m": 4.887096774193548,
                "aprsIn3minRplyUsrRto1m": 0.6722972972972973,
            },
        }
        scores = extract_dsr_scores(payload)
        self.assertEqual(5.0, scores["overall_star"])
        self.assertIn(scores["field_map"]["overall_star"], {"result.mallStarToc", "result.mallStarTomms"})

    def test_real_level_and_serve_and_inspect(self):
        level = {
            "success": True,
            "result": {
                "mallCurLevelDesc": {"level": 4, "gmv": 1},
                "mallCurRights": [],
            },
        }
        serve = {
            "success": True,
            "result": {"cstmrServScore": 3.422299515456466, "readyDate": "2026-07-13"},
        }
        inspect = {
            "success": True,
            "result": {
                "exam": {
                    "latestTask": {"inspectScore": "100", "taskId": 1},
                    "isTodayInspected": True,
                }
            },
        }
        gear = {
            "success": True,
            "result": {
                "score": 100,
                "has_ever_inspected": True,
                "is_today_inspected": True,
            },
        }
        genji = {
            "success": True,
            "result": {
                "serviceStatusList": [
                    {"serviceName": "customer_reply_rate_3min", "ratio": 0.7692},
                    {"serviceName": "customer_reply_rate", "ratio": 0.7692},
                ]
            },
        }
        classic = {
            "success": True,
            "result": [
                {
                    "statDate": "2026-07-14",
                    "descOver50RevScr3m": 4.88,
                    "descOver50LgstRevScr3m": 4.87,
                    "descOver50ServRevScr3m": 4.89,
                }
            ],
        }
        parts = [
            extract_dsr_scores(level),
            extract_dsr_scores(serve),
            extract_dsr_scores(inspect),
            extract_dsr_scores(gear),
            extract_dsr_scores(genji),
            extract_dsr_scores(classic),
        ]
        for p, name in zip(parts, ["level", "serve", "inspect", "gear", "genji", "classic"]):
            self.assertGreaterEqual(p["hit_count"], 1, name)

        merged = merge_metric_extractions(parts)
        self.assertEqual("4", merged["growth_level"])
        self.assertEqual(3.4223, round(float(merged["service_experience_score"]), 4))
        self.assertEqual(100.0, merged["goods_health_score"])
        self.assertEqual(76.92, merged["official_three_min_rate"])
        self.assertEqual(4.88, merged["description"])
        self.assertEqual(4.87, merged["logistics"])
        self.assertEqual(4.89, merged["service"])
        self.assertGreaterEqual(merged["hit_count"], 6)

    def test_dom_home_widgets(self):
        text = (
            "综合体验星级 5.0 星 已超越80%同行 成长层级 4 级 7项权益 "
            "店铺评价分排名 96.39 % 商品体检分 100 分 请继续保持 服务体验分 3.4 分 "
            "询单转化率 42.86 % 如何提高转化率 3分钟人工回复率 76.92 %"
        )
        scores = extract_metrics_from_dom_text(text)
        self.assertEqual(5.0, scores["overall_star"])
        self.assertEqual("4", scores["growth_level"])
        self.assertEqual("96.39%", scores["evaluation_rank"])
        self.assertEqual(100.0, scores["goods_health_score"])
        self.assertEqual(3.4, scores["service_experience_score"])
        self.assertEqual(42.86, scores["inquiry_conversion_rate"])
        self.assertEqual(76.92, scores["official_three_min_rate"])
        self.assertGreaterEqual(scores["hit_count"], 7)



    def test_ignores_rank_and_change_noise(self):
        """真实接口中的 *Rank/*Change/权益 desc 不得污染主指标。"""
        navigator = {
            "success": True,
            "result": {
                "mallStarToc": 5.0,
                "mallStarTomms": 5.0,
                "mallStarTommsChange": 0.0,
                "aprsIn3minRplyUsrRto1m": 0.6723,
                "dsr3m": 4.887,
            },
        }
        serve = {
            "success": True,
            "result": {
                "cstmrServScore": 3.422299515456466,
                "cstmrServScoreWarningStatus": 0,
                "cstmrServRank": 0.3155,
            },
        }
        least = {
            "success": True,
            "result": {
                "leastScoreInfo": [{
                    "mall_level": 4,
                    "cstmr_serv_score": 3.422299515456466,
                    "cstmr_serv_rank": 0.3155,
                    "in3min_rply_usr_rto_1d": 0.6723,
                    "in3min_rply_usr_rto_1d_rank": 0.8300,
                }]
            },
        }
        rights = {
            "success": True,
            "result": {
                "mallCurLevelDesc": {"level": 4},
                "mallCurRights": [{"title": "客服外包", "desc": "按天订购，日咨询量小于等于100"}],
            },
        }
        scores = extract_dsr_scores(navigator)
        self.assertEqual(5.0, scores["overall_star"])
        self.assertNotEqual(0.0, scores["overall_star"] if scores["overall_star"] != 0 else -1)
        self.assertEqual("result.mallStarTomms", scores["field_map"].get("overall_star"))
        serve_scores = extract_dsr_scores(serve)
        self.assertEqual(3.4223, round(float(serve_scores["service_experience_score"]), 4))
        least_scores = extract_dsr_scores(least)
        self.assertEqual(3.4223, round(float(least_scores["service_experience_score"]), 4))
        self.assertEqual(67.23, round(float(least_scores["official_three_min_rate"]), 2))
        rights_scores = extract_dsr_scores(rights)
        self.assertEqual("4", rights_scores["growth_level"])
        self.assertIsNone(rights_scores["description"])

    def test_dom_overrides_api_rank_and_inquiry(self):
        api = extract_dsr_scores({
            "success": True,
            "result": {"mallStarTomms": 5.0, "avgDescRevScrRcatePct3m": 97.23},
        })
        # rank from avgDesc should not be auto-filled as 店铺评价分排名
        self.assertIsNone(api.get("evaluation_rank"))
        dom = extract_metrics_from_dom_text(
            "综合体验星级 5.0 成长层级 4 店铺评价分排名 96.39% 商品体检分 100 服务体验分 3.4 询单转化率 42.86% 3分钟人工回复率 76.92%"
        )
        merged = merge_metric_extractions([
            {**api, "_source_path": "api"},
            {**dom, "_source_path": "dom:/home/"},
        ])
        self.assertEqual("96.39%", merged["evaluation_rank"])
        self.assertEqual(42.86, merged["inquiry_conversion_rate"])


class SanitizeSourcePayloadTests(unittest.TestCase):
    def test_keeps_metadata_only(self):
        raw = sanitize_source_payload(
            endpoint_path="/sydney/api/mallScore/queryMallScore",
            referer_path="/mallScore/index",
            field_map={"description": "result.desc", "overall_star": "data.star"},
            scores={
                "description": 4.8,
                "logistics": None,
                "service": 4.7,
                "overall_star": 4.6,
                "growth_level": "L3",
                "evaluation_rank": None,
                "goods_health_score": 90,
                "service_experience_score": None,
                "inquiry_conversion_rate": 21.5,
                "official_three_min_rate": 88.0,
            },
            discovery=True,
            extra_metrics={"fooScore": 1.2},
        )
        data = json.loads(raw)
        self.assertEqual("/sydney/api/mallScore/queryMallScore", data["endpoint_path"])
        self.assertTrue(data["discovery"])
        self.assertEqual(4.8, data["scores"]["description"])
        self.assertEqual(4.6, data["scores"]["overall_star"])
        self.assertEqual("L3", data["scores"]["growth_level"])
        self.assertEqual(1.2, data["extra_metrics"]["fooScore"])
        blob = raw.lower()
        self.assertNotIn("cookie", blob)
        self.assertNotIn("token", blob)
        self.assertNotIn("password", blob)


class DsrManagerFailureTests(unittest.TestCase):
    def test_fetch_raises_when_no_hits(self):
        manager = DsrManager(shop_id="shop-1", user_id="user-1", prefer_browser=False, candidate_pages=())
        manager._browser_known_endpoint = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("skip"))  # type: ignore
        manager._cookie_request = lambda *a, **k: {"result": {}}  # type: ignore
        with self.assertRaises(DsrAPIError):
            manager.fetch_dsr()


if __name__ == "__main__":
    unittest.main()
