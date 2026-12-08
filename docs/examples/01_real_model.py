"""01 · 真实模型流式调用（思考过程框线 + 正文流式）。

运行前设置 SILICONFLOW_API_KEY 和 SILICONFLOW_MODEL。
思考链需要思考模型（如 DeepSeek-R1 系列）；普通模型只显示正文。
"""
import asyncio

from _render import render_run
from se_agent import AgentConfig, RunOptions, SEAgent, create_siliconflow_model


async def main():
    agent = SEAgent(AgentConfig(
        name="real-model-demo",
        system_prompt="你是简洁的中文助手。",
        model=create_siliconflow_model(),
    ))

    run = agent.run("用三句话介绍 Python。", RunOptions(session_id="real-model"))
    output = await render_run(run)      # 思考框 + 正文流式；返回正文全文

    result = await run
    print(f"\n\n流式累计文本长度: {len(output)}")
    print(f"result.output: {result.output}")
    if result.status != "completed":
        raise RuntimeError(f"模型调用失败: {result.error}")
    if not output.strip():
        raise AssertionError("未收到任何正文增量")


if __name__ == "__main__":
    asyncio.run(main())
