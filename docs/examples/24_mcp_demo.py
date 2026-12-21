"""25-mcp 教程配套：MCP 三大能力接入 agent loop 全链路演示（真实模型）。

先起 MCP server（mcp_demo_server.py，tools + resources + prompts 三大能力齐全），
再用 connect_mcp 把它接进 SEAgent：

1. tools        → 直接进工具表（模型 tool_calls → tools/call → 结果回填循环）
2. resources    → 桥接工具 mcp_read_resource：回答前先读「天气查询使用指南」
3. prompts      → 桥接工具 mcp_get_prompt：取 trip_advisor 模板生成行程建议

运行：PYTHONPATH=项目根 python3 docs/examples/24_mcp_demo.py
"""
import asyncio
import os

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent,
    connect_mcp, create_siliconflow_model,
)

SERVER_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mcp_demo_server.py")


class _ForceTool:
    """第一步强制调用指定工具（保证演示路径确定性）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


async def main() -> None:
    # 1) 连接 MCP server：握手 + 能力发现 + tools → se-agent 工具表
    client, tools = await connect_mcp(["python3", SERVER_SCRIPT])
    print(f"== serverInfo: {client.server_info}")
    print(f"== protocol: {client.protocol_version}，capabilities: {sorted(client.capabilities)}")
    print(f"== 工具表: {[t.name for t in tools]}")
    assert client.server_info.get("name") == "demo-mcp-server"
    assert {"tools", "resources", "prompts"} <= set(client.capabilities)
    assert "get_weather" in [t.name for t in tools]
    assert "mcp_read_resource" in [t.name for t in tools]   # resources 桥接
    assert "mcp_get_prompt" in [t.name for t in tools]      # prompts 桥接

    # 2) agent loop：模型直接看到 MCP 工具，并按指南使用它们
    agent = SEAgent(AgentConfig(
        name="travel-assistant",
        system_prompt=(
            "你是旅行助手。回答天气/行程问题前，必须先用 mcp_read_resource 读取"
            " demo://weather/guide 使用指南并遵守其约定；需要行程建议时用"
            " mcp_get_prompt 取 trip_advisor 模板。严格按工具结果回答。"
        ),
        model=create_siliconflow_model(),
        tools=tools,
        middleware=[_ForceTool("mcp_read_resource")],
        max_steps=8,
    ))

    tool_calls = []
    run = agent.run("我打算去杭州玩 2 天，先告诉我现在天气和空气质量，再给我一份 2 日行程建议",
                    {"session_id": "mcp-demo"})
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent):
            res = ev.result
            name = res.get("name") if isinstance(res, dict) else getattr(res, "name", None)
            state = res.get("state") if isinstance(res, dict) else getattr(res, "state", None)
            if name and state == "success":
                tool_calls.append(name)
    result = await run

    assert result.status == "completed", result.error
    assert "mcp_read_resource" in tool_calls, f"应读取 resource 指南：{tool_calls}"
    assert "get_weather" in tool_calls, f"应调用 MCP 天气工具：{tool_calls}"
    assert "mcp_get_prompt" in tool_calls, f"应获取 prompt 模板：{tool_calls}"
    assert "杭州" in result.output
    assert "模拟数据" in result.output  # 来自 resource 指南的约定（数据需注明）

    print(f"== 工具调用序列: {tool_calls}")
    print(f"== 最终输出: {result.output.strip()[:80]}…")
    print("MCP 三大能力接入 agent loop 演示通过（tools 直连 / resources·prompts 桥接）。")

    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
