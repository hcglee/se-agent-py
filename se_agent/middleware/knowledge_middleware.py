"""KnowledgeMiddleware（对齐 TS src/middleware/knowledge-middleware.ts）：
"要加知识库就是加一个中间件"：
- RAG 自动注入：每次 run 首次请求按用户输入检索 top-k，结果追加进 system
  （恢复重放 run 跳过：state 已含历史，避免重复注入）
- 工具注入：knowledge_search（模型按需主动检索，多轮/改写查询词）
文档经 hash_embedding 离线确定性向量化进 InMemoryVectorStore（零外部服务；
换向量库 = 换传 store/embed 参数）。
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from ..memory.vector.embedding import hash_embedding
from ..memory.vector.in_memory_store import InMemoryVectorStore
from ..tools.knowledge_search import create_knowledge_search_tool
from .inject import append_to_system


class KnowledgeMiddleware:
    name = "knowledge"

    def __init__(self, options: Dict[str, Any]) -> None:
        self._embed = options.get("embed") or (lambda text: hash_embedding(text))
        self._store = options.get("store") or InMemoryVectorStore()
        self._top_k = options.get("topK", 2)
        self._min_score = options.get("minScore", 0.1)
        documents: List[str] = options.get("documents") or []
        # 预建索引（懒执行一次；add 非幂等 push，禁止重复索引）
        self._indexed: Optional[asyncio.Task] = None
        self._documents = documents
        self.tools = [
            create_knowledge_search_tool({
                "store": self._store,
                "embed": self._embed,
                **({"topK": options["topK"]} if options.get("topK") is not None else {}),
                "minScore": self._min_score,
            })
        ]

    def _ensure_index(self) -> Any:
        if self._indexed is None:
            items = [
                {
                    "id": f"kb-{i + 1}",
                    "text": text,
                    "vector": list(self._embed(text)),
                    "meta": {"index": i + 1},
                }
                for i, text in enumerate(self._documents)
            ]
            self._indexed = asyncio.ensure_future(self._store.add(items))
        return self._indexed

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if not getattr(scope.run, "resumed", False):
            await _maybe_await(self._ensure_index())
            input_text = getattr(scope.run, "input", None) or ""
            if input_text:
                hits = await self._store.query(list(self._embed(input_text)), self._top_k)
                hits = [h for h in hits if h.get("score", 0) >= self._min_score]
                if hits:
                    block = "\n\n[知识库检索（依据用户输入自动检索）]\n" + "\n".join(
                        f"{i + 1}. {h['text']}（相关度 {h.get('score', 0):.3f}）" for i, h in enumerate(hits)
                    )
                    append_to_system(scope.request, block)
        await next()


async def _maybe_await(v: Any) -> Any:
    if v is None:
        return None
    import inspect

    if inspect.isawaitable(v):
        return await v
    return v
