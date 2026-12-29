import unittest
from unittest.mock import patch

from Channel.pinduoduo.utils.API.product_manager import ProductAPIError, ProductManager


class ProductManagerParsingTests(unittest.TestCase):
    def test_current_merchant_goods_schema_maps_required_fields(self):
        parsed = ProductManager._parse_product_list({
            "success": True,
            "errorCode": 0,
            "result": {
                "total": 1,
                "goods_list": [{
                    "id": 967879063643,
                    "goods_name": "阅读架",
                    "thumb_url": "https://img.example.test/goods.jpeg",
                    "sku_group_price": [4820, 7320],
                    "market_price": 13990,
                    "sold_quantity": 97,
                    "sold_quantity_for_thirty_days": 92,
                    "quantity": 203,
                    "goods_type": 1,
                    "is_onsale": True,
                    "brand_name": "测试品牌",
                    "cat_name": "学习用品",
                }],
            },
        })

        self.assertEqual("merchant_goods_list_v2", parsed["schema"])
        self.assertEqual(1, parsed["total"])
        self.assertEqual(0, parsed["invalid_items"])
        product = parsed["products"][0]
        self.assertEqual(967879063643, product["goods_id"])
        self.assertEqual("阅读架", product["goods_name"])
        self.assertEqual("48.20-73.20", product["price"])
        self.assertEqual(4820, product["price_min"])
        self.assertEqual(7320, product["price_max"])
        self.assertEqual(97, product["sold_quantity"])
        self.assertEqual(92, product["sold_quantity_30d"])
        self.assertEqual(203, product["quantity"])
        self.assertTrue(product["is_on_sale"])

    def test_legacy_recommend_goods_schema_remains_compatible(self):
        parsed = ProductManager._parse_product_list({
            "success": True,
            "result": {
                "total": 1,
                "onSaleGoods": [{
                    "goodsId": 10001,
                    "goodsName": "旧接口商品",
                    "thumbUrl": "https://img.example.test/legacy.jpeg",
                    "minOnSaleGroupPrice": 1990,
                    "maxOnSaleGroupPrice": 2990,
                    "soldQuantity": 12,
                    "soldQuantity30d": 5,
                    "quantity": 8,
                    "goodsTag": {"marketingTags": ["热卖", "新品"]},
                }],
            },
        })

        self.assertEqual("legacy_recommend_goods", parsed["schema"])
        product = parsed["products"][0]
        self.assertEqual(10001, product["goods_id"])
        self.assertEqual("19.90-29.90", product["price"])
        self.assertEqual("热卖, 新品", product["tag"])

    def test_unknown_success_schema_is_not_silently_treated_as_empty_shop(self):
        with self.assertRaises(ProductAPIError):
            ProductManager._parse_product_list({
                "success": True,
                "result": {"unexpected_records": []},
            })

    def test_nonempty_unrecognizable_items_are_not_silently_dropped(self):
        with self.assertRaises(ProductAPIError):
            ProductManager._parse_product_list({
                "success": True,
                "result": {"total": 1, "goods_list": [{"title": "缺少商品ID"}]},
            })

    def test_browser_request_only_passes_controlled_pagination_and_does_not_return_raw_payload(self):
        captured = {}

        async def fake_capture(profile, path, referer, *, request_payload=None, timeout_ms=45000):
            captured.update({
                "profile": profile,
                "path": path,
                "referer": referer,
                "request_payload": request_payload,
            })
            return {
                "success": True,
                "errorCode": 0,
                "internal_cookie": "do-not-return",
                "result": {
                    "total": 1,
                    "sessionId": "do-not-return",
                    "goods_list": [{
                        "id": 1,
                        "goods_name": "安全商品",
                        "sku_group_price": [100],
                    }],
                },
            }

        manager = ProductManager(prefer_browser=True)
        with patch.object(
            manager, "_get_account_credentials", return_value=("profile-name", "secret-password")
        ), patch(
            "Channel.pinduoduo.pdd_login.capture_merchant_api_response", new=fake_capture
        ):
            result = manager.get_product_list(page=2, size=33)

        self.assertTrue(result["success"])
        self.assertEqual(ProductManager.LIST_PATH, captured["path"])
        self.assertEqual(ProductManager.LIST_REFERER, captured["referer"])
        self.assertEqual({"page": 2, "size": 33}, captured["request_payload"])
        serialized = repr(result)
        self.assertNotIn("secret-password", serialized)
        self.assertNotIn("do-not-return", serialized)
        self.assertNotIn("sessionId", serialized)
        self.assertNotIn("cookie", serialized.lower())



    def test_product_detail_extracts_images_and_detail_text(self):
        parsed = ProductManager._parse_product_detail({
            "success": True,
            "result": {
                "goods_id": 20002,
                "goods_name": "儿童阅读架",
                "thumb_url": "https://img.pddpic.com/goods/main.jpeg",
                "gallery": [
                    "https://img.pddpic.com/goods/gallery1.jpeg",
                    "https://img.pddpic.com/goods/gallery2.jpeg",
                ],
                "detail_gallery": [
                    {"url": "https://img.pddpic.com/goods/detail1.png"},
                ],
                "goods_desc": "铝合金材质，可调节高度，适合儿童学习。",
                "skus": [
                    {
                        "specInfo": [
                            {"parent_name": "颜色", "spec_name": "米白"},
                            {"parent_name": "尺寸", "spec_name": "标准款"},
                        ]
                    }
                ],
                "cats": [{"name": "学习用品"}, {"name": "阅读架"}],
            },
        })
        self.assertEqual(20002, parsed["goods_id"])
        self.assertEqual("儿童阅读架", parsed["goods_name"])
        self.assertEqual("https://img.pddpic.com/goods/main.jpeg", parsed["thumb_url"])
        self.assertIn("https://img.pddpic.com/goods/main.jpeg", parsed["image_urls"])
        self.assertIn("https://img.pddpic.com/goods/gallery1.jpeg", parsed["image_urls"])
        self.assertIn("https://img.pddpic.com/goods/detail1.png", parsed["image_urls"])
        self.assertIn("铝合金材质", parsed["detail_text"])
        self.assertTrue(any("颜色" in s for s in parsed["specifications"]))
        self.assertTrue(any("商品分类" in s for s in parsed["specifications"]))

    def test_product_list_collects_gallery_urls(self):
        parsed = ProductManager._parse_product_list({
            "success": True,
            "errorCode": 0,
            "result": {
                "total": 1,
                "goods_list": [{
                    "id": 30003,
                    "goods_name": "多图商品",
                    "thumb_url": "https://img.pddpic.com/goods/thumb.jpeg",
                    "carousel_gallery": [
                        "https://img.pddpic.com/goods/c1.jpeg",
                        "https://img.pddpic.com/goods/c2.jpeg",
                    ],
                    "sku_group_price": [1990],
                    "sold_quantity": 3,
                    "quantity": 10,
                    "is_onsale": True,
                }],
            },
        })
        product = parsed["products"][0]
        self.assertEqual("https://img.pddpic.com/goods/thumb.jpeg", product["thumb_url"])
        self.assertIn("https://img.pddpic.com/goods/thumb.jpeg", product["image_urls"])
        self.assertIn("https://img.pddpic.com/goods/c1.jpeg", product["image_urls"])


if __name__ == "__main__":
    unittest.main()
