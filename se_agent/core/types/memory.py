"""记忆契约（一切皆中间件终态，对齐 TS src/core/types/memory.ts）：记忆能力全部以
中间件形态存在——内置参考实现 MemoryMiddleware（对话记忆/会话分桶/store 背书/压缩）、
KnowledgeMiddleware（RAG 注入），自定义记忆 = 自写记忆中间件。本文件只保留压缩端口与
向量原语类型。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional, Protocol, Union, runtime_checkable

from .llm import ChatMessage

if TYPE_CHECKING:
    from .run import RunContext


class CompressionOutcome(dict):
    """压缩结果：messages 为压缩后的**新列表** + summarized 是否产生了摘要
    （透传给 memory_compacted 事件）。返回入参原列表 = 本次无可压缩。"""


@runtime_checkable
class MemoryCompressor(Protocol):
    """记忆压缩器（端口）：历史超过触发阈值时由记忆中间件调用，压缩策略由实现方
    自定义（摘要、截断、滚动窗口、检索重建上下文……）。内置参考实现见
    memory/compressors.py（TruncateCompressor / SummarizeCompressor），经记忆中间件的
    `compression.compressor` 接入。

    契约：返回压缩后的**新列表**（不要原地修改入参——实现以"是否返回原列表"判定
    无可压缩）；tool_call/tool_result 配对不拆散由实现自行保证（内置实现已处理）。
    """

    def compress(
        self, messages: List[ChatMessage], ctx: Any
    ) -> Union[CompressionOutcome, Any]:
        """压缩本次历史；ctx 为 RunContext（sessionId/logger/emit）。"""
        ...


class VectorItem(dict):
    """VectorStore 条目的轻量 dict（id/text/vector/meta）。"""


class VectorSearchHit(VectorItem):
    """带 score 的条目。"""


@runtime_checkable
class VectorStore(Protocol):
    """向量存储抽象：内置 InMemoryVectorStore，可扩展接入任意向量库。"""

    async def add(self, items: List[VectorItem]) -> None: ...
    async def query(self, vector: List[float], k: int) -> List[VectorSearchHit]: ...
    def size(self) -> int: ...
    def clear(self) -> None: ...
    def snapshot(self) -> Any: ...
    def restore(self, data: Any) -> None: ...
