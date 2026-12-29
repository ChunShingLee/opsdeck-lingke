"""从 Obsidian 权威知识库获取商品知识。"""
from pydantic import BaseModel, Field

from Agent.CustomerAgent.custom.tool_decorator import agent_tool


class GetProductKnowledgeParams(BaseModel):
    goods_id: int = Field(..., description="商品ID（必须提供）")
    shop_id: int = Field(..., description="店铺ID（必须提供）")


@agent_tool(
    name="get_product_knowledge",
    description=(
        "从 Obsidian 权威知识库获取指定商品的成分、使用方法、规格、价格等知识；"
        "Vault 不可用时禁止使用 SQLite 旧正文自动回复。"
    ),
    param_model=GetProductKnowledgeParams,
)
def get_product_knowledge(params: GetProductKnowledgeParams) -> str:
    if not params.shop_id:
        return "[错误：缺少店铺ID，无法获取商品知识]"
    if not params.goods_id:
        return "[错误：缺少商品ID，无法获取商品知识]"
    try:
        from database.knowledge_service import KnowledgeRuntimeUnavailable, KnowledgeService

        row = KnowledgeService().get_runtime_product_by_goods_id(
            params.shop_id, params.goods_id
        )
    except KnowledgeRuntimeUnavailable as exc:
        return f"[Obsidian 知识库暂不可用，已停止知识自动回复：{exc}]"
    except Exception as exc:
        return f"[Obsidian 产品知识读取失败：{exc}]"
    if not row:
        return "未在 Obsidian 中找到该商品知识。"
    lines = ["【产品知识｜Obsidian】", f"商品：{row.goods_name}（ID: {row.goods_id}）"]
    if row.price:
        lines.append(f"价格：{row.price}")
    if row.specifications:
        lines.append(f"规格：{row.specifications}")
    if row.extracted_content:
        lines.append(row.extracted_content)
    return "\n".join(lines)
