"""MCP（Model Context Protocol）适配：tools / resources / prompts 三大能力接入。

两条路径：
- create_mcp_tools：已有 tools 列表 + call_fn 的轻量包装（对齐 TS 占位版）
- McpClient / connect_mcp：真实 stdio JSON-RPC client——握手、能力发现、
  tools 直接进 agent loop，resources/prompts 以桥接工具按需访问
"""
from .mcp_tools import create_mcp_tools
from .mcp_client import McpClient, McpError, connect_mcp, create_mcp_session_tools

__all__ = [
    "create_mcp_tools",
    "McpClient",
    "McpError",
    "connect_mcp",
    "create_mcp_session_tools",
]
