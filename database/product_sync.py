"""
产品知识自动同步服务
=================

从拼多多 API 拉取商品列表并调用多模态 LLM 分析。商品知识通过
``KnowledgeService`` 先写入 Obsidian 权威正文，再刷新 SQLite 兼容索引；
Vault 暂不可用时仅进入显式待同步队列，绝不会被 Agent 当作运行时知识。
"""
import asyncio
import threading
from typing import Optional, Callable, List, Dict, Any
from dataclasses import dataclass
import json
import time

from openai import AsyncOpenAI
from config import get_config

from Channel.pinduoduo.utils.API.product_manager import ProductManager
from database.knowledge_service import KnowledgeService
from utils.obsidian_bridge import ObsidianBridge
from utils.logger_loguru import get_logger

logger = get_logger("ProductSync")


@dataclass
class SyncProgress:
    """同步进度。

    ``total`` 保留为当前处理阶段的任务数；``platform_total``、``fetched``、
    ``scheduled`` 和 ``skipped`` 用来区分“平台没有商品”和“增量同步全部跳过”。
    """
    total: int
    current: int
    success: int
    failed: int
    current_goods_name: str
    cancelled: bool = False
    phase: str = "fetching"
    platform_total: int = 0
    fetched: int = 0
    scheduled: int = 0
    skipped: int = 0
    invalid_items: int = 0


class ProductSyncError(RuntimeError):
    """商品同步无法安全继续。"""


class ProductSyncService:
    """产品知识自动同步服务"""

    def __init__(
        self,
        knowledge_service=None,
        request_delay: float = 1.0,
        obsidian_bridge: Optional[ObsidianBridge] = None,
    ):
        """
        初始化

        Args:
            knowledge_service: Obsidian 权威正文 + SQLite 兼容索引服务
            request_delay: API请求间隔（秒），避免限流
            obsidian_bridge: 测试或显式注入的 Obsidian 权威存储层
        """
        self.knowledge_service = knowledge_service or KnowledgeService(obsidian_bridge=obsidian_bridge)
        self._obsidian_bridge = obsidian_bridge
        self.request_delay = request_delay
        self._cancellation_event = threading.Event()
        logger.info("ProductSyncService 初始化成功")

    def _knowledge_writer(self) -> Optional[ObsidianBridge]:
        """Compatibility helper returning the authoritative Obsidian writer."""
        return self.knowledge_service._bridge_or_none()

    @staticmethod
    def _product_note_title(product: Dict[str, Any]) -> str:
        goods_id = product.get("goods_id")
        return f"商品-{product.get('goods_name') or f'goods_{goods_id}'}"

    @staticmethod
    def _product_note_content(
        self,
        product: Dict[str, Any],
        *,
        detail: Optional[Dict[str, Any]] = None,
        extracted_content: Optional[str] = None,
    ) -> str:
        detail = detail or {}
        lines = [
            "## 商品基础信息",
            "",
            f"- 商品 ID：`{product.get('goods_id', '')}`",
            f"- 商品名称：{product.get('goods_name') or ''}",
        ]
        for label, key in (
            ("价格", "price"), ("最低价", "price_min"), ("最高价", "price_max"),
            ("销量", "sold_quantity"), ("主图", "thumb_url"),
        ):
            value = product.get(key)
            if value not in (None, ""):
                lines.append(f"- {label}：{value}")
        image_urls: List[str] = []
        for source in (product, detail):
            for item in source.get("image_urls") or []:
                if item and item not in image_urls:
                    image_urls.append(item)
        if not image_urls and product.get("thumb_url"):
            image_urls = [product.get("thumb_url")]
        if image_urls:
            lines.extend(["", "## 主图 / 详情图", ""])
            # 全量写入，不截断；客服/人工可直接核对是否漏图
            for idx, url in enumerate(image_urls, 1):
                lines.append(f"{idx}. {url}")
            lines.append("")
            lines.append(f"> 共 {len(image_urls)} 张图（主图+轮播+详情，按抓取顺序）")
        detail_text = (detail.get("detail_text") or "").strip()
        if detail_text:
            lines.extend(["", "## 详情页文案", "", detail_text])
        specifications = detail.get("specifications")
        if specifications:
            lines.extend([
                "", "## 商品规格", "", "```json",
                json.dumps(specifications, ensure_ascii=False, indent=2), "```",
            ])
        lines.extend([
            "", "## 客服知识 / 卖点说明", "",
            (extracted_content or "商品详情知识待提取。").strip(),
        ])
        return "\n".join(lines).strip()

    def _upsert_product_note(
        self,
        writer: ObsidianBridge,
        *,
        shop_id: int,
        product: Dict[str, Any],
        detail: Optional[Dict[str, Any]] = None,
        extracted_content: Optional[str] = None,
    ) -> Dict[str, Any]:
        goods_id = int(product["goods_id"])
        return writer.upsert_product_note(
            shop_id=str(shop_id),
            goods_id=goods_id,
            title=self._product_note_title(product),
            content=self._product_note_content(
                product, detail=detail, extracted_content=extracted_content,
            ),
            tags=["商品", "自动同步", f"goods-{goods_id}"],
        )

    def cancel(self) -> None:
        """取消同步"""
        self._cancellation_event.set()
        logger.info("同步已取消")

    def is_cancelled(self) -> bool:
        """检查是否已取消"""
        return self._cancellation_event.is_set()

    def _reset_cancellation(self) -> None:
        """重置取消事件"""
        self._cancellation_event.clear()

    async def sync_shop(
        self,
        shop_id: int,
        shop_db_id: int,
        user_id: str,
        is_full_sync: bool = False,
        progress_callback: Optional[Callable[[SyncProgress], None]] = None,
    ) -> SyncProgress:
        """
        同步店铺产品知识（两阶段同步）

        第一阶段：快速抓取商品基本信息并写入 Obsidian（随后刷新 SQLite 索引）
        第二阶段：批量异步识别商品详情并更新 Obsidian 权威知识

        Args:
            shop_id: 店铺ID（拼多多的shop_id）
            shop_db_id: SQLite shops.id，作为产品知识的业务关联键
            user_id: 用户ID（用于拼多多API认证）
            is_full_sync: True=全量同步，False=增量同步（仅同步本地不存在的商品）
            progress_callback: 进度回调，每次更新进度调用

        Returns:
            最终同步进度
        """
        self._reset_cancellation()
        knowledge = self.knowledge_service
        pm = ProductManager(shop_id=str(shop_id), user_id=user_id)

        # ================== 第一阶段：快速抓取商品列表 ==================
        logger.info("=== 第一阶段：开始抓取商品列表 ===")

        # 首次请求直接复用第一页数据，避免重复调用平台接口。
        page_size = 50
        first_page = pm.get_product_list(page=1, size=page_size)
        if not first_page.get("success"):
            message = str(first_page.get("error_msg") or "获取商品列表失败")[:300]
            logger.error(f"获取商品列表失败: {message}")
            raise ProductSyncError(message)

        platform_total = max(0, int(first_page.get("total") or 0))
        progress = SyncProgress(
            total=platform_total,
            current=0,
            success=0,
            failed=0,
            current_goods_name="",
            phase="fetching",
            platform_total=platform_total,
            invalid_items=int(first_page.get("invalid_items") or 0),
        )
        logger.info(f"平台报告在售商品 {platform_total} 个，开始抓取商品列表...")

        all_products: List[Dict[str, Any]] = []
        seen_goods_ids = set()

        def append_products(items: List[Dict[str, Any]]) -> int:
            added = 0
            for product in items:
                goods_id = product.get("goods_id")
                if goods_id in (None, ""):
                    progress.invalid_items += 1
                    continue
                key = str(goods_id)
                if key in seen_goods_ids:
                    continue
                seen_goods_ids.add(key)
                all_products.append(product)
                added += 1
            progress.fetched = len(all_products)
            progress.current = progress.fetched
            if all_products:
                progress.current_goods_name = all_products[-1].get("goods_name", "")
            return added

        append_products(list(first_page.get("products") or []))
        if progress_callback:
            progress_callback(progress)

        current_page = 2
        has_more = bool(first_page.get("has_more")) or progress.fetched < platform_total
        while has_more:
            if self.is_cancelled():
                progress.cancelled = True
                logger.info("同步已被用户取消")
                break

            page_result = pm.get_product_list(page=current_page, size=page_size)
            if not page_result.get("success"):
                message = str(page_result.get("error_msg") or f"获取第 {current_page} 页失败")[:300]
                logger.error(message)
                raise ProductSyncError(message)

            progress.invalid_items += int(page_result.get("invalid_items") or 0)
            products = list(page_result.get("products") or [])
            if not products:
                if progress.fetched < platform_total:
                    raise ProductSyncError(
                        f"商品列表在第 {current_page} 页提前结束：平台总数 {platform_total}，实际获取 {progress.fetched}"
                    )
                break

            added = append_products(products)
            if added == 0 and progress.fetched < platform_total:
                raise ProductSyncError("商品列表分页重复，无法安全完成全量抓取")
            if progress_callback:
                progress_callback(progress)

            current_page += 1
            has_more = bool(page_result.get("has_more")) or progress.fetched < platform_total
            await asyncio.sleep(self.request_delay)

        if self.is_cancelled():
            return progress

        progress.fetched = len(all_products)
        logger.info(f"第一阶段完成：平台 {platform_total} 个，实际获取 {progress.fetched} 个")

        # 增量同步筛选：只处理本地不存在的商品。
        products_to_process: List[Dict[str, Any]] = []
        if not is_full_sync:
            for product in all_products:
                goods_id = int(product["goods_id"])
                if knowledge.get_product_by_goods_id(shop_db_id, goods_id):
                    progress.skipped += 1
                else:
                    products_to_process.append(product)
            logger.info(
                f"增量同步: 平台商品 {platform_total}，获取 {progress.fetched}，"
                f"需要同步 {len(products_to_process)}，已存在跳过 {progress.skipped}"
            )
        else:
            products_to_process = all_products

        progress.scheduled = len(products_to_process)

        # ================== 第一阶段B：快速保存商品基本信息 ==================
        logger.info("=== 开始快速保存商品基本信息 ===")
        progress.phase = "saving_basic"
        progress.total = len(products_to_process)
        progress.current = 0
        progress.success = 0
        progress.failed = 0

        for idx, product in enumerate(products_to_process):
            if self.is_cancelled():
                progress.cancelled = True
                break

            goods_id = product.get("goods_id")
            goods_name = product.get("goods_name", f"goods_{goods_id}")
            progress.current = idx + 1
            progress.current_goods_name = goods_name

            try:
                # 阶段一先落基础信息；图库/详情/厚知识在阶段二补齐。
                # add_or_update_product 不会用 None 覆盖已有 extracted_content。
                knowledge.add_or_update_product(
                    shop_db_id,
                    int(goods_id),
                    goods_name,
                    price=product.get("price"),
                    price_min=product.get("price_min"),
                    price_max=product.get("price_max"),
                    sold_quantity=product.get("sold_quantity"),
                    thumb_url=product.get("thumb_url"),
                    image_urls=product.get("image_urls") or None,
                )
                progress.success += 1
                logger.debug(f"商品基本信息已写入 Obsidian 并刷新 SQLite 索引: {goods_name} (ID: {goods_id})")
            except Exception as e:
                logger.error(f"保存商品基本信息失败 {goods_id}: {e}")
                progress.failed += 1
                continue

            if progress_callback:
                progress_callback(progress)

        if self.is_cancelled():
            logger.info("同步已取消")
            return progress

        logger.info(f"商品基本信息保存完成: 成功 {progress.success}, 失败 {progress.failed}")

        # ================== 第二阶段：并发提取详细知识 ==================
        logger.info("=== 第二阶段：开始并发提取商品详细知识 ===")
        progress.phase = "extracting"
        progress.current = 0
        progress.success = 0
        progress.failed = 0

        # 使用线程安全的计数器
        from threading import Lock
        counter_lock = Lock()

        async def process_single_product(product: Dict[str, Any]):
            """处理单个商品的知识提取"""
            if self.is_cancelled():
                return

            goods_id = product.get("goods_id")
            goods_name = product.get("goods_name", f"goods_{goods_id}")

            # 更新当前处理商品名称
            with counter_lock:
                progress.current_goods_name = goods_name
                if progress_callback:
                    progress_callback(progress)

            logger.debug(f"正在提取知识: {goods_name} (ID: {goods_id})")

            try:
                # 获取商品详情
                detail = pm.get_product_detail(goods_id)
                await asyncio.sleep(self.request_delay)

                if not detail["success"]:
                    logger.error(f"获取商品详情失败: {goods_id}, {detail.get('error_msg')}")
                    with counter_lock:
                        progress.failed += 1
                        progress.current += 1
                        if progress_callback:
                            progress_callback(progress)
                    return

                product_info = detail["product_info"]

                # 调用LLM提取知识
                extracted = await self._extract_product_knowledge(product, product_info)

                specifications = product_info.get("specifications")
                specifications_json = (
                    json.dumps(specifications, ensure_ascii=False)
                    if specifications is not None else None
                )
                # 合并列表+详情图片，写入笔记全量图库
                image_urls: list[str] = []
                for source in (product, product_info):
                    for item in source.get("image_urls") or []:
                        url = str(item or "").strip()
                        if url and url not in image_urls:
                            image_urls.append(url)
                thumb = str(product_info.get("thumb_url") or product.get("thumb_url") or "").strip()
                if thumb and thumb not in image_urls:
                    image_urls.insert(0, thumb)
                detail_text = str(product_info.get("detail_text") or "").strip() or None

                # Obsidian 先提交；Vault 不可用时只生成待同步项，不进入 Agent 运行时。
                knowledge.add_or_update_product(
                    shop_db_id,
                    int(goods_id),
                    goods_name,
                    price=product.get("price"),
                    price_min=product.get("price_min"),
                    price_max=product.get("price_max"),
                    sold_quantity=product.get("sold_quantity"),
                    thumb_url=product.get("thumb_url") or thumb or None,
                    specifications=specifications_json,
                    extracted_content=extracted,
                    image_urls=image_urls,
                    detail_text=detail_text,
                )

                with counter_lock:
                    progress.success += 1
                    progress.current += 1
                    logger.info(f"商品知识提取成功: {goods_name} (ID: {goods_id})")
                    if progress_callback:
                        progress_callback(progress)

            except Exception as e:
                logger.error(f"提取商品知识失败 {goods_id}: {e}")
                with counter_lock:
                    progress.failed += 1
                    progress.current += 1
                    if progress_callback:
                        progress_callback(progress)

        # 并发处理，控制并发数量避免限流
        max_concurrent = 3  # 最多3个并发
        semaphore = asyncio.Semaphore(max_concurrent)

        async def process_with_semaphore(product: Dict[str, Any]):
            async with semaphore:
                if not self.is_cancelled():
                    await process_single_product(product)

        # 创建所有任务
        tasks = [process_with_semaphore(product) for product in products_to_process]

        # 运行所有任务
        await asyncio.gather(*tasks)

        progress.phase = "completed"
        logger.info(
            f"同步完成: 平台 {progress.platform_total}，获取 {progress.fetched}，"
            f"待处理 {progress.scheduled}，跳过 {progress.skipped}，"
            f"成功 {progress.success}，失败 {progress.failed}"
        )
        return progress

    async def _extract_product_knowledge(
        self,
        list_product: Dict[str, Any],
        detail_product: Dict[str, Any],
    ) -> str:
        """
        调用LLM提取产品知识

        Args:
            list_product: 商品列表中的商品信息
            detail_product: 商品详情信息

        Returns:
            LLM提取的产品知识文本
        """
        # 读取LLM配置
        model_name = get_config("llm.model_name", "gpt-4o")
        api_key = get_config("llm.api_key", "")
        api_base = get_config("llm.api_base", None)

        if not api_key:
            logger.warning("LLM API key not configured, returning basic info only")
            return self._format_basic_info(list_product, detail_product)

        # 创建客户端
        client = AsyncOpenAI(
            api_key=api_key,
            base_url=api_base,
            timeout=120.0,
        )

        # 构建 prompt：列表主图 + 详情页多图/文案
        specifications = detail_product.get("specifications", [])
        detail_text = (detail_product.get("detail_text") or "").strip()
        image_urls: List[str] = []
        for source in (list_product, detail_product):
            for item in source.get("image_urls") or []:
                url = str(item or "").strip()
                if url and url not in image_urls:
                    image_urls.append(url)
        thumb_url = str(
            detail_product.get("thumb_url") or list_product.get("thumb_url") or ""
        ).strip()
        if thumb_url and thumb_url not in image_urls:
            image_urls.insert(0, thumb_url)
        # 全量入库；送给多模态模型时只送可识别格式，上限 40 张
        def _vision_ok(url: str) -> bool:
            lower = (url or "").lower().split("?", 1)[0]
            # 模型只稳支持 jpeg/png/webp/ico；gif/bmp 等易 400
            if any(lower.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".ico")):
                return True
            # 无后缀 CDN：拼多多常见 jpeg/webp，允许尝试
            if any(token in lower for token in ("pddpic", "yangkeduo", "t00img", "commimg", "/img/")):
                return not any(lower.endswith(ext) for ext in (".gif", ".bmp", ".svg", ".mp4", ".webm"))
            return False

        vision_image_urls = [u for u in image_urls if _vision_ok(u)][:40]
        if len(image_urls) > len(vision_image_urls):
            logger.info(
                f"商品图片 {len(image_urls)} 张，视觉识别使用 {len(vision_image_urls)} 张可识别格式；全部 URL 仍写入笔记"
            )

        system_prompt = """你是电商产品知识提取助手。请根据商品信息、主图/轮播/详情图与详情文案，整理「客服可直接回复」的厚实产品知识。

必须输出 JSON：
{
  "brand": "品牌",
  "origin": "产地",
  "ingredients": "材质/材料/成分",
  "spec_quantity": "规格/数量/重量/容量/套装内容（尽量写清）",
  "suitable_age": "适用年龄（尽量具体，如3岁以上）",
  "weight": "重量/净重/克重（图文有则提取）",
  "package_contents": "包装清单/配件（图文有则逐条）",
  "shelf_life": "保质期",
  "description": "200-400字产品说明，含卖点、场景、材质、玩法",
  "key_points": ["卖点1", "卖点2", "...尽量6-12条，具体可核验"],
  "usage": "使用方法与安全注意（儿童玩具强调监护/防误食）",
  "faq": [
    {"question": "常见问题", "answer": "可直接发给买家的答案"},
    ...
  ],
  "image_facts": ["从图片直接读到的信息：文字、规格、重量、年龄、配件等"]
}

硬性要求：
1. 优先从图中文字/详情文案提取：适用年龄、重量、规格、配件清单、安全提示、玩法
2. 禁止空话和夸张承诺；禁止编造图文没有的数字
3. FAQ 至少覆盖：适龄、怎么玩/用法、包含什么、安全注意、规格差异（如有多 SKU）
4. 信息缺失字段用空字符串；不要用“详见商品页”敷衍能从图文读出的内容
5. 输出必须是合法 JSON"""

        user_content: List[Dict[str, Any]] = [
            {
                "type": "text",
                "text": f"""商品名称: {list_product.get('goods_name')}
商品价格: {list_product.get('price')}
已售数量: {list_product.get('sold_quantity')}
规格: {json.dumps(specifications, ensure_ascii=False)}
详情页文案:
{detail_text or '（无）'}
全部图片数: {len(image_urls)}
本轮视觉输入图片数: {len(vision_image_urls)}
请尽量从图文提取：适用年龄、重量/克重、配件清单、规格差异、安全注意、玩法，并整理客服可用 FAQ。
"""
            }
        ]

        for url in vision_image_urls:
            user_content.append({
                "type": "image_url",
                "image_url": {"url": url},
            })

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        try:
            response = await client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.3,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content.strip()
            logger.debug(f"LLM输出: {content}")

            # 兼容模型包一层 ```json ... ``` 的情况
            if content.startswith("```"):
                lines = content.splitlines()
                if lines and lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].strip().startswith("```"):
                    lines = lines[:-1]
                content = "\n".join(lines).strip()

            # 尝试解析JSON
            try:
                data = json.loads(content)
                # 记录提取到的规格信息
                logger.debug(f"提取到的规格字段 - brand: {data.get('brand')}, origin: {data.get('origin')}, ingredients: {data.get('ingredients')}, spec_quantity: {data.get('spec_quantity')}, suitable_age: {data.get('suitable_age')}, shelf_life: {data.get('shelf_life')}")

                # 格式化输出
                output_parts = [f"# {list_product.get('goods_name')}"]
                output_parts.append("")
                # 产品规格信息
                spec_info = []
                if data.get("brand") and data["brand"].strip():
                    spec_info.append(f"- **品牌**: {data['brand']}")
                if data.get("origin") and data["origin"].strip():
                    spec_info.append(f"- **产地**: {data['origin']}")
                if data.get("ingredients") and data["ingredients"].strip():
                    spec_info.append(f"- **产品成分**: {data['ingredients']}")
                if data.get("spec_quantity") and data["spec_quantity"].strip():
                    spec_info.append(f"- **规格/数量**: {data['spec_quantity']}")
                if data.get("suitable_age") and data["suitable_age"].strip():
                    spec_info.append(f"- **适用年龄**: {data['suitable_age']}")
                if data.get("weight") and str(data.get("weight")).strip():
                    spec_info.append(f"- **重量**: {data['weight']}")
                if data.get("package_contents") and str(data.get("package_contents")).strip():
                    spec_info.append(f"- **包装清单**: {data['package_contents']}")
                if data.get("shelf_life") and data["shelf_life"].strip():
                    spec_info.append(f"- **保质期**: {data['shelf_life']}")
                if spec_info:
                    output_parts.append("## 产品规格")
                    output_parts.extend(spec_info)
                    output_parts.append("")
                if data.get("description"):
                    output_parts.append("## 产品描述")
                    output_parts.append(data["description"])
                    output_parts.append("")
                if data.get("key_points") and isinstance(data["key_points"], list):
                    output_parts.append("## 产品卖点")
                    for i, point in enumerate(data["key_points"], 1):
                        output_parts.append(f"{i}. {point}")
                    output_parts.append("")
                if data.get("usage"):
                    output_parts.append("## 使用说明")
                    output_parts.append(data["usage"])
                    output_parts.append("")
                if data.get("image_facts") and isinstance(data["image_facts"], list) and data["image_facts"]:
                    output_parts.append("## 图片识别要点")
                    for i, fact in enumerate(data["image_facts"], 1):
                        output_parts.append(f"{i}. {fact}")
                    output_parts.append("")
                if data.get("faq") and isinstance(data["faq"], list):
                    output_parts.append("## 常见问题")
                    for faq in data["faq"]:
                        output_parts.append(f"**Q:** {faq.get('question')}")
                        output_parts.append(f"**A:** {faq.get('answer')}")
                        output_parts.append("")

                result = "\n".join(output_parts).strip()
                return result

            except json.JSONDecodeError:
                # 如果解析失败，返回原始内容
                logger.warning(f"LLM输出不是合法JSON，返回原始内容: {content[:100]}...")
                return content

        except Exception as e:
            logger.error(f"LLM调用失败: {e}")
            # 降级返回基本信息
            return self._format_basic_info(list_product, detail_product)

    def _format_basic_info(
        self,
        list_product: Dict[str, Any],
        detail_product: Dict[str, Any],
    ) -> str:
        """LLM调用失败时，格式化基本信息"""
        output = [f"# {list_product.get('goods_name')}"]
        output.append("")
        if list_product.get("price"):
            output.append(f"**价格**: {list_product.get('price')}")
        if list_product.get("sold_quantity"):
            output.append(f"**已售**: {list_product.get('sold_quantity')} 件")
        specs = detail_product.get("specifications", [])
        if specs:
            output.append("")
            output.append("**规格信息**:")
            for spec in specs:
                output.append(f"- {spec}")
        detail_text = (detail_product.get("detail_text") or "").strip()
        if detail_text:
            output.append("")
            output.append("**详情页文案**:")
            output.append(detail_text[:1500])
        image_urls = detail_product.get("image_urls") or list_product.get("image_urls") or []
        if image_urls:
            output.append("")
            output.append("**相关图片**:")
            for url in image_urls[:6]:
                output.append(f"- {url}")
        return "\n".join(output).strip()
