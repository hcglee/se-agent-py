"""00 · 最小真实模型示例：一个会调用工具的 Agent。

运行前设置：
    export SILICONFLOW_API_KEY="你的密钥"
    export SILICONFLOW_MODEL="支持 function calling 的模型 ID"
    PYTHONPATH=/workspace python3 docs/examples/00_hello.py
"""
import asyncio

from se_agent import (
    AgentConfig,
    RunCompletedEvent,
    RunOptions,
    SEAgent,
    TextDeltaEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
    create_siliconflow_model,
    tool,
)


@tool
async def add(a: int, b: int) -> str:
    """计算两个整数的和。

    Args:
        a: 第一个加数
        b: 第二个加数
    """
    return str(a + b)


async def main():
    model = create_siliconflow_model()
    agent = SEAgent(AgentConfig(
        name="calculator",
        system_prompt=(
            "你是计算器。遇到加法必须调用 add 工具，不要心算；"
            "拿到工具结果后，用一句中文给出最终答案。"
        ),
        model=model,
        tools=[add],
        max_steps=5,
    ))

    run = agent.run("请计算 23 加 19。", RunOptions(session_id="demo-real-model"))

    print("=== 事件流 ===")
    async for ev in run:
        if isinstance(ev, TextDeltaEvent):
            print(ev.delta, end="", flush=True)
        elif isinstance(ev, ToolCallStartedEvent):
            print(f"\n[工具开始] {ev.call.name}: {ev.call.arguments}")
        elif isinstance(ev, ToolCallCompletedEvent):
            print(f"\n[工具完成] {ev.result}")
        elif isinstance(ev, RunCompletedEvent):
            print(f"\n[完成] 步数={ev.steps}")

    result = await run
    print("\n=== 最终结果 ===")
    print(f"状态: {result.status}")
    print(f"输出: {result.output}")
    print(f"步数: {result.steps}")
    if result.status != "completed":
        raise RuntimeError(f"Agent 运行未完成: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
