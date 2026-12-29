"""搜索 Obsidian 中的平台规则与客服知识。"""
from pydantic import BaseModel, Field

from Agent.CustomerAgent.custom.tool_decorator import agent_tool


class SearchCustomerServiceKnowledgeParams(BaseModel):
    query: str = Field(..., description="搜索关键词（必须提供）")
    shop_id: int = Field(..., description="店铺ID（必须提供）")


@agent_tool(
    name="search_customer_service_knowledge",
    description=(
        "从 Obsidian 权威知识库搜索平台规则、售后政策、常见问题、物流等客服知识；"
        "Vault 不可用时禁止使用 SQLite 旧正文自动回复。"
    ),
    param_model=SearchCustomerServiceKnowledgeParams,
)
def search_customer_service_knowledge(params: SearchCustomerServiceKnowledgeParams) -> str:
    if not params.shop_id:
        return "[错误：缺少店铺ID，无法搜索客服知识]"
    if not params.query:
        return "[错误：缺少搜索关键词，无法搜索客服知识]"
    try:
        from database.knowledge_service import KnowledgeRuntimeUnavailable, KnowledgeService

        result = KnowledgeService().search_runtime_knowledge(
            params.shop_id, query=params.query, limit=8
        )
    except KnowledgeRuntimeUnavailable as exc:
        return f"[Obsidian 知识库暂不可用，已停止知识自动回复：{exc}]"
    except Exception as exc:
        return f"[Obsidian 知识库读取失败：{exc}]"

    platform = result.get("platform_knowledge", [])
    customer = result.get("customer_service_knowledge", [])
    if not platform and not customer:
        return "未在 Obsidian 中找到相关平台规则/客服知识。"

    lines = []
    if platform:
        lines.append("【平台规则】")
        for index, row in enumerate(platform, 1):
            lines.append(f"{index}. {row.title}\n  {row.content}")
    if customer:
        lines.append("【客服知识】")
        for index, row in enumerate(customer, 1):
            lines.append(f"{index}. {row.title}\n  {row.content}")
    return "\n".join(lines)
