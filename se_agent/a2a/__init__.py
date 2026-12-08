"""A2A（Agent2Agent）协议适配：se-agent 与开放世界 agent 互操作的标准协议层。

两个方向，组合层实现、零内核改动（与 MCP 接入一致：外围互操作协议）：
- 暴露侧 serve_a2a：本地 agent → A2A server（AgentCard 发现 + JSON-RPC/SSE 传输）
- 消费侧 create_a2a_agent：远端 A2A agent → AgentLike 进委派树
"""
from .a2a_agent import create_a2a_agent
from .a2a_server import A2aServer, serve_a2a

__all__ = ["serve_a2a", "A2aServer", "create_a2a_agent"]
