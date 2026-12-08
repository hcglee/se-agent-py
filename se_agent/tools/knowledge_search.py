"""knowledge_search 工具（对齐 TS src/tools/knowledge-search.ts）：把 VectorStore 暴露给
模型——RAG 自动注入（KnowledgeMiddleware）之外的第二种知识获取路径，由模型按需主动检索
（ReAct 循环内多轮检索、自主改写查询词）。与 KnowledgeMiddleware 共享同一 store + embed
即共享同一知识库与向量空间。
"""
from __future__ import annotations

from typing import Any, Dict, Optional


def create_knowledge_search_tool(options: Dict[str, Any]) -> Any:
    embed = options.get("embed")
    store = options["store"]
    top_k = options.get("topK", 3)
    min_score = options.get("minScore", 0.1)

    if embed is None:
        from ..memory.vector.embedding import hash_embedding

        embed = hash_embedding

    async def _execute(args: dict, ctx: Any = None) -> str:
        k = args.get("k")
        k = int(k) if isinstance(k, (int, float)) and k > 0 else top_k
        query = str(args.get("query") or "")
        hits = await store.query(list(embed(query)), k)
        hits = [h for h in hits if h.get("score", 0) >= min_score]
        if not hits:
            return "知识库中没有相关资料"
        return "\n".join(f"{i + 1}. {h['text']}（相关度 {h.get('score', 0):.3f}）" for i, h in enumerate(hits))

    class _ToolObj:
        pass

    tool = _ToolObj()
    tool.name = "knowledge_search"
    tool.description = "在知识库中检索与查询相关的资料（公司制度、产品信息、领域知识等）。需要不在对话中的事实信息时调用。"
    tool.parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "检索关键词或问题"},
            "k": {"type": "number", "description": "返回条数，默认 3"},
        },
        "required": ["query"],
    }
    tool.parallel = True
    tool.execute = _execute
    return tool
