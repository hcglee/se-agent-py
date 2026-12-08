"""01 · 真实模型流式调用。

运行前设置 SILICONFLOW_API_KEY 和 SILICONFLOW_MODEL。
"""
import asyncio

from se_agent import AgentConfig, RunOptions, SEAgent, TextDeltaEvent, create_siliconflow_model


async def main():
    agent = SEAgent(AgentConfig(
        name="real-model-demo",
        system_prompt="你是简洁的中文助手。",
        model=create_siliconflow_model(),
    ))

    run = agent.run("用三句话介绍 Python。", RunOptions(session_id="real-model"))
    text = ""
    async for ev in run:
        if isinstance(ev, TextDeltaEvent):
            text += ev.delta
            print(ev.delta, end="", flush=True)

    result = await run
    print(f"\n\n事件累计文本长度: {len(text)}")
    print(f"result.output: {result.output}")
    if result.status != "completed":
        raise RuntimeError(f"模型调用失败: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
