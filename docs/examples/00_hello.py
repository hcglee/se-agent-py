"""00 · 最小真实模型示例：一个会调用工具的 Agent。

运行前设置：
    export SILICONFLOW_API_KEY="你的密钥"
    export SILICONFLOW_MODEL="支持 function calling 的模型 ID"
    PYTHONPATH=/workspace python3 docs/examples/00_hello.py

输出样式：思考过程灰色框线包裹、正文流式、工具调用 ▶/✓ 行（见 _render.py）。
"""
import asyncio

from _render import render_run
from se_agent import (
    AgentConfig,
    RunOptions,
    SEAgent,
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
    output = await render_run(run)      # 流式渲染：思考框 / 正文 / 工具行

    result = await run
    print("\n=== 最终结果 ===")
    print(f"状态: {result.status}，步数: {result.steps}，tokens: {result.usage.total_tokens if result.usage else 0}")
    if result.status != "completed":
        raise RuntimeError(f"Agent 运行未完成: {result.error}")
    if "42" not in (result.output or ""):
        raise AssertionError(f"最终输出缺少计算结果: {result.output}")


if __name__ == "__main__":
    asyncio.run(main())
