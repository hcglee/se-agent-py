"""ToolRegistry 实现（对齐 TS src/tools/registry.ts）。"""
from __future__ import annotations

from typing import Any, Dict, List

from ..core.errors import SEError


class DictTool:
    """dict 形态工具（如 SkillMiddleware 产出）的适配器：统一为属性访问，
    registry / executor / parallel 判断无需感知两种形态。"""

    def __init__(self, d: Dict[str, Any]) -> None:
        self.name = d.get("name")
        self.description = d.get("description")
        self.parameters = d.get("parameters")
        self.parallel = d.get("parallel", True)
        self.execute = d.get("execute")


class ToolRegistryImpl:
    def __init__(self) -> None:
        self._tools: Dict[str, Any] = {}

    def register(self, tool: Any) -> None:
        if isinstance(tool, dict):
            tool = DictTool(tool)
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
