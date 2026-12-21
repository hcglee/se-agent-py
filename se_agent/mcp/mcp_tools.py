"""MCP tools 包装（对齐 TS src/mcp/mcp-tools.ts）——占位 stub。

MCP 协议本身复杂，这里提供 createMcpTools 的骨架，
把 tools 字典转为 se-agent Tool 列表，实际 MCP client 由用户注入。
"""
from __future__ import annotations

from typing import Any, Callable, List, Optional


def create_mcp_tools(
    mcp_tools: List[dict],
    *,
    call_fn: Optional[Callable[[str, dict], Any]] = None,
) -> List[Any]:
    """把 MCP server 暴露的 tools 转成 se-agent Tool 列表。

    mcp_tools: 每个元素形如 { name, description, inputSchema }
    call_fn: 调用底层 MCP client 的函数 (name, args) -> str | dict
    """
    if call_fn is None:
        call_fn = lambda _name, _args: "(MCP client 未注入 call_fn)"

    tools = []
    for t in mcp_tools:
        name = t["name"]
        description = t.get("description", "")
        parameters = t.get("inputSchema") or {"type": "object", "properties": {}}

        async def execute(args: dict, ctx: Any = None, _name: str = name) -> Any:
            result = await call_fn(_name, args)
            return result if isinstance(result, str) else str(result)

        class _T:
            pass

        tool = _T()
        tool.name = name
        tool.description = description
        tool.parameters = parameters
        tool.parallel = True
        tool.execute = execute
        tools.append(tool)
    return tools
