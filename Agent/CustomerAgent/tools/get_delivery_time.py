"""Read the current product's delivery promise from the knowledge base and live detail."""
from __future__ import annotations

import re
from typing import Iterable

from pydantic import BaseModel, Field

from Agent.CustomerAgent.custom.tool_decorator import agent_tool
from Channel.pinduoduo.utils.API.product_manager import ProductManager
from database.knowledge_service import KnowledgeRuntimeUnavailable, KnowledgeService


class GetDeliveryTimeParams(BaseModel):
    goods_id: int = Field(..., description="当前咨询商品ID（必须提供）")
    shop_id: int = Field(..., description="店铺ID（必须提供）")
    user_id: str = Field(..., description="客服账号ID（必须提供，用于读取商家后台详情）")


_DELIVERY_PATTERN = re.compile(
    r".{0,48}(?:发货|发出|预计|承诺|配送|送达).{0,80}", re.IGNORECASE
)


def _delivery_lines(text: str) -> list[str]:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if not compact:
        return []
    lines: list[str] = []
    for match in _DELIVERY_PATTERN.finditer(compact):
        candidate = match.group(0).strip(" ，,。；;：:")
        if candidate and candidate not in lines:
            lines.append(candidate)
    return lines[:4]


def _format(source: str, goods_name: str, lines: Iterable[str]) -> str:
    values = [line for line in lines if line]
    if not values:
        return ""
    name = str(goods_name or "当前商品").strip()
    return "【发货时效查询】\n来源：{}\n商品：{}\n{}".format(
        source,
        name,
        "\n".join(f"- {line}" for line in values),
    )


@agent_tool(
    name="get_delivery_time",
    description=(
        "买家问当前商品什么时候发货、多久发出、预计几天到时使用。先查 Obsidian 商品知识；"
        "若没有明确时效，再只读查询当前商品的商家后台详情，提取明确的发货/预计/承诺信息。"
        "若两处都没有明确时间，返回未找到，禁止编造固定发货天数。"
    ),
    param_model=GetDeliveryTimeParams,
)
def get_delivery_time(params: GetDeliveryTimeParams) -> str:
    if not params.goods_id or not params.shop_id or not str(params.user_id).strip():
        return "[错误：缺少当前商品、店铺或客服账号，无法查询发货时效]"

    goods_name = ""
    try:
        row = KnowledgeService().get_runtime_product_by_goods_id(params.shop_id, params.goods_id)
        if row:
            goods_name = str(getattr(row, "goods_name", "") or "")
            found = _delivery_lines(getattr(row, "extracted_content", ""))
            if found:
                return _format("Obsidian 商品知识", goods_name, found)
    except KnowledgeRuntimeUnavailable:
        # Detail lookup remains safe and read-only when the Vault temporarily cannot be read.
        pass
    except Exception:
        pass

    try:
        result = ProductManager(shop_id=str(params.shop_id), user_id=str(params.user_id)).get_product_detail(params.goods_id)
    except Exception as exc:
        return f"[发货时效查询失败：{str(exc)[:160]}]"
    if not isinstance(result, dict) or not result.get("success"):
        return "[未找到明确发货时效：商品详情暂时无法读取，禁止编造固定时间。]"

    detail = result.get("product_info") or {}
    goods_name = str(detail.get("goods_name") or goods_name or "当前商品")
    found = _delivery_lines(detail.get("detail_text", ""))
    if found:
        return _format("商家后台当前商品详情", goods_name, found)
    return "[未找到明确发货时效：商品知识和当前商品详情均未提供具体时间，禁止编造固定发货天数。]"
