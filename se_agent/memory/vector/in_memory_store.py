"""InMemoryVectorStore（对齐 TS src/memory/vector/in-memory-store.ts）。"""
from __future__ import annotations

import copy
from typing import Any, List

from ...core.errors import SEError
from .cosine import cosine_similarity


class InMemoryVectorStore:
    def __init__(self) -> None:
        self._items: List[dict] = []

    async def add(self, items: List[dict]) -> None:
        self._items.extend(items)

    async def query(self, vector: List[float], k: int) -> List[dict]:
        hits = []
        for item in self._items:
            score = cosine_similarity(vector, item["vector"])
            hits.append({**item, "score": score})
        hits.sort(key=lambda h: -h["score"])
        return hits[: max(0, k)]

    def size(self) -> int:
        return len(self._items)

    def clear(self) -> None:
        self._items.clear()

    def snapshot(self) -> Any:
        return copy.deepcopy(self._items)

    def restore(self, data: Any) -> None:
        if not isinstance(data, list):
            raise SEError("InMemoryVectorStore.restore：数据格式不正确")
        self._items = copy.deepcopy(data)
