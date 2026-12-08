"""ToolRegistry 实现（对齐 TS src/tools/registry.ts）。"""
from __future__ import annotations

from typing import Any, Dict, List

from ..core.errors import SEError


class ToolRegistryImpl:
    def __init__(self) -> None:
        self._tools: Dict[str, Any] = {}

    def register(self, tool: Any) -> None:
        name = tool.name
        if name in self._tools:
            raise SEError(f"工具重名: {name}")
        self._tools[name] = tool

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Any | None:
        return self._tools.get(name)

    def has(self, name: str) -> bool:
        return name in self._tools

    def list(self) -> List[Any]:
        return list(self._tools.values())

    def schemas(self) -> List[dict]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]
