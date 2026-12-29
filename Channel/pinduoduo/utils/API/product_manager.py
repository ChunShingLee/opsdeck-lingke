"""拼多多商家后台商品域只读适配器。

商品列表优先复用已登录商家后台页面自身发出的请求，避免在代码中固化动态
风控 Header 或过时请求体。适配器只返回产品知识同步需要的最小字段，不记录
Cookie、请求 Header 或平台原始响应。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..base_request import BaseRequest


class ProductAPIError(RuntimeError):
    """商品只读接口或响应结构不符合预期。"""


def _int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _text(value: Any, limit: int = 1000) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _first(mapping: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value not in (None, ""):
            return value
    return None


def _numeric_range(value: Any) -> Tuple[Optional[int], Optional[int]]:
    values: List[int] = []
    source: Iterable[Any]
    if isinstance(value, (list, tuple, set)):
        source = value
    else:
        source = (value,)
    for item in source:
        number = _int(item)
        if number is not None and number >= 0:
            values.append(number)
    return (min(values), max(values)) if values else (None, None)


def _format_price(min_price: Optional[int], max_price: Optional[int]) -> Optional[str]:
    if min_price is None and max_price is None:
        return None
    if min_price is None:
        min_price = max_price
    if max_price is None:
        max_price = min_price
    if min_price == max_price:
        return f"{min_price / 100:.2f}"
    return f"{min_price / 100:.2f}-{max_price / 100:.2f}"


def _tag_text(goods: Dict[str, Any]) -> str:
    values: List[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str):
            clean = value.strip()
            if clean and clean not in values:
                values.append(clean[:80])
        elif isinstance(value, dict):
            add(
                value.get("name")
                or value.get("text")
                or value.get("title")
                or value.get("label")
                or value.get("tag_name")
            )
        elif isinstance(value, list):
            for item in value:
                add(item)

    goods_tag = goods.get("goodsTag")
    if isinstance(goods_tag, dict):
        add(goods_tag.get("marketingTags"))
    for key in ("labels", "market_labels", "tag_category_list", "activity_title"):
        add(goods.get(key))
    return ", ".join(values[:20])



def _looks_like_image_url(value: str) -> bool:
    text = (value or "").strip()
    if not text or not text.startswith(("http://", "https://")):
        return False
    lower = text.lower().split("?", 1)[0]
    if any(lower.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")):
        return True
    # 拼多多图床常见无后缀 CDN 路径
    return any(token in lower for token in ("/img/", "pddpic", "yangkeduo", "t00img", "commimg", "goods"))


def _collect_image_urls(payload: Any, *, limit: int = 200) -> List[str]:
    """从商品列表/详情 JSON 中尽量收齐主图、轮播与详情图 URL（默认高上限，避免漏图）。"""
    urls: List[str] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        if len(urls) >= limit:
            return
        if isinstance(value, dict):
            candidate = _first(
                value,
                "url",
                "src",
                "image_url",
                "imageUrl",
                "thumb_url",
                "thumbUrl",
                "hd_url",
                "hdUrl",
                "pic_url",
                "picUrl",
                "origin_url",
                "originUrl",
                "zoom_url",
                "zoomUrl",
            )
            if candidate:
                add(candidate)
            # 常见嵌套字段再扫一遍
            for nested_key in ("url", "src", "image", "img", "pic"):
                if nested_key in value:
                    add(value.get(nested_key))
            return
        if not isinstance(value, str):
            return
        clean = value.strip()
        if not _looks_like_image_url(clean):
            return
        if clean in seen:
            return
        seen.add(clean)
        urls.append(clean[:1500])

    preferred_keys = {
        "thumb_url", "thumburl", "hd_thumb_url", "hdthumburl", "image_url", "imageurl",
        "banner_url", "bannerurl", "carousel_gallery", "carouselgallery", "gallery",
        "gallery_url", "galleryurl", "detail_gallery", "detailgallery", "top_gallery",
        "topgallery", "sku_thumb_url", "skuthumburl", "white_thumb_url", "whitethumburl",
        "pic_url", "picurl", "pic_list", "piclist", "image_list", "imagelist", "images",
        "banner", "banners", "carousel", "detail_pic", "detailpic", "goods_gallery",
        "goodsgallery", "view_image", "viewimage", "decoration", "detail_gallery_list",
        "detailgallerylist", "gallery_list", "gallerylist", "carousel_list", "carousellist",
        "top_gallery_list", "topgallerylist", "sku_gallery", "skugallery", "material_list",
        "materiallist", "content_list", "contentlist", "picture", "pictures", "photo",
        "photos", "album", "albums", "detail_image", "detailimage", "detail_images",
        "detailimages", "goods_image", "goodsimage", "goods_images", "goodsimages",
    }

    def walk(node: Any, *, depth: int = 0, force: bool = False) -> None:
        if len(urls) >= limit or depth > 10 or node is None:
            return
        if isinstance(node, str):
            if force or _looks_like_image_url(node):
                add(node)
            return
        if isinstance(node, dict):
            for key, value in node.items():
                key_l = str(key).lower().replace("-", "").replace("_", "")
                interesting = force or key_l in preferred_keys or any(
                    token in key_l
                    for token in (
                        "image", "img", "thumb", "gallery", "banner", "carousel",
                        "pic", "photo", "album", "material", "decoration", "cover",
                    )
                )
                if interesting:
                    if isinstance(value, (list, tuple)):
                        for item in value:
                            if isinstance(item, str):
                                add(item)
                            else:
                                walk(item, depth=depth + 1, force=True)
                    elif isinstance(value, str):
                        add(value)
                    else:
                        walk(value, depth=depth + 1, force=True)
                elif isinstance(value, (dict, list, tuple)):
                    walk(value, depth=depth + 1, force=False)
            return
        if isinstance(node, (list, tuple)):
            for item in list(node)[:300]:
                walk(item, depth=depth + 1, force=force)

    walk(payload)
    return urls


def _collect_detail_text(payload: Any, *, limit: int = 4000) -> str:
    """提取详情文案/属性，供视觉模型与客服卖点整理。"""
    chunks: List[str] = []
    seen: set[str] = set()

    def add_text(value: Any, *, max_len: int = 800) -> None:
        if value is None:
            return
        if isinstance(value, (list, tuple)):
            for item in value:
                add_text(item, max_len=max_len)
            return
        if isinstance(value, dict):
            name = _text(
                _first(value, "name", "key", "label", "title", "parent_name", "parentName", "property_name"),
                100,
            )
            val = _text(
                _first(value, "value", "values", "content", "desc", "text", "property_value", "spec_name", "specName"),
                500,
            )
            if name and val:
                add_text(f"{name}: {val}", max_len=max_len)
            elif val:
                add_text(val, max_len=max_len)
            elif name:
                add_text(name, max_len=max_len)
            return
        text = str(value).strip()
        if not text or text in seen:
            return
        if _looks_like_image_url(text):
            return
        seen.add(text)
        chunks.append(text[:max_len])

    text_keys = {
        "goods_desc", "goodsdesc", "description", "detail", "detail_text", "detailtext",
        "goods_property", "goodsproperty", "property", "properties", "selling_point",
        "sellingpoint", "sell_point", "sellpoint", "service_promise", "servicepromise",
        "warm_tips", "warmtips", "notice", "material", "ingredients", "usage", "content",
        "rich_text", "richtext", "decoration", "goods_name", "goodsname", "title",
    }

    def walk(node: Any, *, depth: int = 0) -> None:
        if depth > 6 or node is None or sum(len(c) for c in chunks) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                key_l = str(key).lower().replace("-", "").replace("_", "")
                if key_l in text_keys or any(
                    token in key_l for token in ("desc", "detail", "property", "point", "material", "tip", "notice", "promise")
                ):
                    add_text(value)
                elif isinstance(value, (dict, list, tuple)):
                    walk(value, depth=depth + 1)
            return
        if isinstance(node, (list, tuple)):
            for item in list(node)[:60]:
                walk(item, depth=depth + 1)

    walk(payload)
    merged = "\n".join(chunks).strip()
    return merged[:limit]


class ProductManager(BaseRequest):
    """拼多多商品列表与商品详情只读 API。"""

    BASE = "https://mms.pinduoduo.com"
    LIST_PATH = "/vodka/v2/mms/query/display/mall/goodsList"
    LIST_REFERER = "/goods/goods_list"
    DETAIL_PATH = "/glide/v2/mms/query/commit/on_shop/detail"

    def __init__(
        self,
        shop_id: str = None,
        user_id: str = None,
        cookies=None,
        *,
        prefer_browser: bool = True,
    ):
        super().__init__(shop_id=shop_id, user_id=user_id)
        self.prefer_browser = bool(prefer_browser)
        self.max_retries = 0  # 商品域只读同步不自动重放，避免触发平台频控。
        if cookies:
            self.update_cookies(cookies)

    def _headers(self, referer_path: str) -> Dict[str, str]:
        headers = {
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json;charset=UTF-8",
            "origin": self.BASE,
            "referer": f"{self.BASE}{referer_path}",
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
        }
        anti_content = self.cookies.get("anti_content") or self.cookies.get("anti-content")
        if anti_content:
            headers["anti-content"] = str(anti_content)
        return headers

    @staticmethod
    def _validated_payload(response: Any, endpoint: str) -> Dict[str, Any]:
        if not isinstance(response, dict):
            raise ProductAPIError(f"{endpoint} 未返回有效 JSON")
        success = response.get("success")
        error_code = response.get("errorCode")
        if error_code is None:
            error_code = response.get("error_code")
        success_codes = {None, 0, "0", 1000000, "1000000"}
        if success is False or (success is not True and error_code not in success_codes):
            message = (
                response.get("errorMsg")
                or response.get("error_msg")
                or response.get("message")
                or "平台接口返回失败"
            )
            raise ProductAPIError(f"{endpoint}：{str(message)[:200]}")
        result = response.get("result")
        if not isinstance(result, dict):
            raise ProductAPIError(f"{endpoint} 响应结构已变化")
        return response

    def _browser_response(
        self,
        path: str,
        referer_path: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        credentials = self._get_account_credentials()
        if not credentials or not credentials[0]:
            raise ProductAPIError("没有可复用的浏览器登录会话")
        from Channel.pinduoduo.pdd_login import capture_merchant_api_response
        from utils.async_helper import run_async_in_thread

        try:
            return run_async_in_thread(
                capture_merchant_api_response(
                    str(credentials[0]),
                    path,
                    referer_path,
                    request_payload=payload,
                ),
                timeout=75.0,
            )
        except Exception as exc:
            raise ProductAPIError(f"{path} 浏览器只读同步失败：{str(exc)[:200]}") from exc

    @staticmethod
    def _list_request(page: int, size: int) -> Dict[str, Any]:
        return {
            "is_onsale": 1,
            "out_goods_sn_gray_flag": True,
            "page": page,
            "pre_sale_type": 4,
            "shipment_time_type": 3,
            "size": size,
            "sold_out": 0,
        }

    def get_product_list(self, page: int = 1, size: int = 10) -> Dict[str, Any]:
        """获取当前店铺在售商品列表。

        未识别的平台响应会明确返回失败，不能被解释为“店铺有 0 个商品”。
        """
        page = max(1, int(page))
        size = min(max(1, int(size)), 100)
        request_payload = self._list_request(page, size)
        try:
            if self.prefer_browser:
                response = self._browser_response(
                    self.LIST_PATH,
                    self.LIST_REFERER,
                    {"page": page, "size": size},
                )
            else:
                response = self.post(
                    f"{self.BASE}{self.LIST_PATH}",
                    json_data=request_payload,
                    headers=self._headers(self.LIST_REFERER),
                )
            self._validated_payload(response, self.LIST_PATH)
            parsed = self._parse_product_list(response)
            products = parsed["products"]
            total = parsed["total"]
            return {
                "success": True,
                "products": products,
                "total": total,
                "page": page,
                "page_size": size,
                "has_more": page * size < total,
                "schema": parsed["schema"],
                "invalid_items": parsed["invalid_items"],
            }
        except ProductAPIError as exc:
            self.logger.error(f"获取商品列表失败: {exc}")
            return {
                "success": False,
                "error_msg": str(exc)[:300],
                "products": [],
                "total": 0,
                "page": page,
                "page_size": size,
                "has_more": False,
            }

    @classmethod
    def _parse_product_list(cls, response_data: Dict[str, Any]) -> Dict[str, Any]:
        result_data = response_data.get("result")
        if not isinstance(result_data, dict):
            raise ProductAPIError("商品列表响应缺少 result")

        if "goods_list" in result_data:
            goods_list = result_data.get("goods_list")
            schema = "merchant_goods_list_v2"
        elif "goodsList" in result_data:
            goods_list = result_data.get("goodsList")
            schema = "merchant_goods_list_camel"
        elif "onSaleGoods" in result_data:
            goods_list = result_data.get("onSaleGoods")
            schema = "legacy_recommend_goods"
        else:
            raise ProductAPIError("商品列表响应结构已变化，未找到已知商品列表字段")

        if not isinstance(goods_list, list):
            raise ProductAPIError("商品列表字段类型异常")

        products: List[Dict[str, Any]] = []
        invalid_items = 0
        for goods in goods_list:
            product = cls._normalize_product(goods)
            if product is None:
                invalid_items += 1
                continue
            products.append(product)

        # 非空平台列表若全部无法识别，必须失败，避免静默同步为空。
        if goods_list and not products:
            raise ProductAPIError("商品列表字段存在，但商品 ID/名称结构无法识别")

        total = _int(_first(result_data, "total", "totalCount", "total_count"))
        if total is None:
            total = len(products)
        if total < len(products):
            total = len(products)
        return {
            "products": products,
            "total": total,
            "schema": schema,
            "invalid_items": invalid_items,
        }

    @staticmethod
    def _normalize_product(goods: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(goods, dict):
            return None
        goods_id = _int(_first(goods, "goods_id", "goodsId", "id"))
        goods_name = _text(_first(goods, "goods_name", "goodsName", "name"), 500)
        if goods_id is None or goods_id <= 0 or not goods_name:
            return None

        min_price, max_price = _numeric_range(
            _first(goods, "sku_group_price", "on_sale_group_price", "group_price")
        )
        if min_price is None:
            promotion = goods.get("promotion_goods")
            if isinstance(promotion, dict):
                min_price = _int(_first(promotion, "min_price", "minPrice"))
                max_price = _int(_first(promotion, "max_price", "maxPrice"))
        if min_price is None:
            min_price = _int(
                _first(
                    goods,
                    "minOnSaleGroupPrice",
                    "min_on_sale_group_price",
                    "minGroupPrice",
                    "min_group_price",
                )
            )
            max_price = _int(
                _first(
                    goods,
                    "maxOnSaleGroupPrice",
                    "max_on_sale_group_price",
                    "maxGroupPrice",
                    "max_group_price",
                )
            )
        if min_price is None:
            sku_prices: List[Any] = []
            for sku in goods.get("sku_list") or goods.get("skus") or []:
                if isinstance(sku, dict) and sku.get("isOnsale", sku.get("is_onsale", True)):
                    sku_prices.append(_first(sku, "groupPrice", "group_price", "normalPrice", "normal_price"))
            min_price, max_price = _numeric_range(sku_prices)
        if min_price is not None and max_price is None:
            max_price = min_price

        thumb_url = _text(
            _first(goods, "thumb_url", "thumbUrl", "hd_thumb_url", "image_url"),
            1000,
        )
        image_urls = _collect_image_urls(goods, limit=200)
        if thumb_url and thumb_url not in image_urls:
            image_urls = [thumb_url, *image_urls]
        elif not thumb_url and image_urls:
            thumb_url = image_urls[0]

        return {
            "goods_id": goods_id,
            "goods_name": goods_name,
            "thumb_url": thumb_url,
            "image_urls": image_urls,
            "price": _format_price(min_price, max_price),
            "price_min": min_price,
            "price_max": max_price,
            "market_price": _int(_first(goods, "market_price", "marketPrice")),
            "sold_quantity": _int(_first(goods, "sold_quantity", "soldQuantity", "sales")) or 0,
            "sold_quantity_30d": _int(
                _first(
                    goods,
                    "sold_quantity_for_thirty_days",
                    "sold_quantity_30d",
                    "soldQuantity30d",
                )
            ) or 0,
            "quantity": _int(_first(goods, "quantity", "stock", "stockQuantity")) or 0,
            "goods_type": _first(goods, "goods_type", "goodsType"),
            "is_on_sale": bool(_first(goods, "is_onsale", "isOnSale", "is_on_sale")),
            "brand_name": _text(_first(goods, "brand_name", "brandName"), 200),
            "category_name": _text(_first(goods, "cat_name", "categoryName"), 200),
            "goods_url": _text(_first(goods, "goods_url", "goodsUrl"), 1000),
            "tag": _tag_text(goods),
        }

    def get_product_detail(self, goods_id: int) -> Dict[str, Any]:
        """根据商品 ID 获取只读详情和规格。"""
        goods_id = _int(goods_id)
        if goods_id is None or goods_id <= 0:
            return {"success": False, "error_msg": "商品ID不能为空"}
        try:
            response = self.post(
                f"{self.BASE}{self.DETAIL_PATH}",
                json_data={"goods_id": goods_id},
                headers=self._headers(self.LIST_REFERER),
            )
            self._validated_payload(response, self.DETAIL_PATH)
            return {"success": True, "product_info": self._parse_product_detail(response)}
        except ProductAPIError as exc:
            self.logger.error(f"获取商品详情失败 (goods_id={goods_id}): {exc}")
            return {"success": False, "error_msg": str(exc)[:300]}

    @staticmethod
    def _parse_product_detail(response_data: Dict[str, Any]) -> Dict[str, Any]:
        result_data = response_data.get("result")
        if not isinstance(result_data, dict):
            raise ProductAPIError("商品详情响应结构已变化")

        specifications: List[str] = []
        skus: Sequence[Any] = result_data.get("skus") or result_data.get("sku_list") or []
        if isinstance(skus, list):
            for sku in skus:
                if not isinstance(sku, dict):
                    continue
                spec_value = sku.get("spec")
                if isinstance(spec_value, str) and spec_value.strip():
                    specifications.append(spec_value.strip()[:500])
                    continue
                specs = spec_value or sku.get("specInfo") or sku.get("spec_info") or []
                if not isinstance(specs, list):
                    continue
                parts: List[str] = []
                for item in specs:
                    if not isinstance(item, dict):
                        continue
                    parent = _text(_first(item, "parent_name", "parentName"), 100)
                    name = _text(_first(item, "spec_name", "specName", "name", "value"), 200)
                    if name:
                        parts.append(f"{parent}: {name}" if parent else name)
                if parts:
                    specifications.append(" | ".join(parts))

        cats = result_data.get("cats") or []
        if isinstance(cats, list):
            names = [
                _text(cat.get("name") if isinstance(cat, dict) else cat, 100)
                for cat in cats
            ]
            names = [name for name in names if name]
            if names:
                specifications.append(f"商品分类: {' > '.join(names)}")

        goods_id = _int(_first(result_data, "goods_id", "goodsId", "id"))
        goods_name = _text(_first(result_data, "goods_name", "goodsName", "name"), 500)
        thumb_url = _text(
            _first(
                result_data,
                "thumb_url",
                "thumbUrl",
                "hd_thumb_url",
                "hdThumbUrl",
                "image_url",
                "imageUrl",
            ),
            1000,
        )
        image_urls = _collect_image_urls(result_data, limit=200)
        if thumb_url and thumb_url not in image_urls:
            image_urls = [thumb_url, *image_urls]
        elif not thumb_url and image_urls:
            thumb_url = image_urls[0]
        # 详情文案尽量收全，避免卖点只剩标题概括
        detail_text = _collect_detail_text(result_data, limit=20000)

        return {
            "goods_id": goods_id,
            "goods_name": goods_name,
            "thumb_url": thumb_url,
            "image_urls": image_urls,
            "detail_text": detail_text,
            "specifications": specifications[:50],
        }
