"""10-mcp 教程配套：MCP 适配层——create_mcp_tools 把 MCP server 工具接进 se-agent。

真实场景 call_fn 由官方 MCP client SDK 的 call_tool 提供；本示例用本地 dict
实现模拟 client，聚焦适配层用法（schema 转换 + 调用转发）。

运行：PYTHONPATH=项目根 python3 docs/examples/20_mcp_demo.py
"""
import asyncio

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent,
    create_siliconflow_model, create_mcp_tools,
)
from _render import StreamRenderer


class _ForceTool:
    """第一步强制模型调用指定工具（保证演示确定性）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


# 1) MCP server 暴露的 tools（shapes 与 MCP 协议一致：name/description/inputSchema）
MCP_SERVER_TOOLS = [
    {
        "name": "get_weather",
        "description": "查询城市天气",
        "inputSchema": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
]

# 2) MCP client 的调用实现（真实项目：mcp.ClientSession.call_tool）
MCP_BACKEND = {
    "get_weather": lambda args: f"{args.get('city')}：晴，22°C，湿度 40%",
}


async def call_fn(name: str, args: dict):
    backend = MCP_BACKEND.get(name)
    if backend is None:
        raise RuntimeError(f"MCP server 未实现工具 {name}")
    return backend(args)


async def main() -> None:
    tools = create_mcp_tools(MCP_SERVER_TOOLS, call_fn=call_fn)
    assert tools[0].name == "get_weather"

    agent = SEAgent(AgentConfig(
        name="weather-bot",
        system_prompt="你是天气助手。必须调用 get_weather 查询后再回答。",
        model=create_siliconflow_model(),
        tools=tools,
        middleware=[_ForceTool("get_weather")],
        max_steps=3,
    ))

    called = []
    renderer = StreamRenderer()
    run = agent.run("北京今天天气怎么样？")
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent) and ev.result.get("name") == "get_weather":
            called.append(str(ev.result.get("content", "")))
        renderer.feed(ev)
    renderer.close()
    result = await run

    assert result.status == "completed", result.error
    assert called and "22°C" in called[0], called
    assert "22°C" in result.output, "MCP 工具结果应进入最终回答"
    print(f"\n== MCP 工具回执：{called[0]}")
    print("MCP 适配层演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
