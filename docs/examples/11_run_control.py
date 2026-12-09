"""05-control 教程配套：运行控制——vars 变量替换 / inject 插话 / abort 取消 / interrupt 暂停。

运行：PYTHONPATH=项目根 python3 docs/examples/11_run_control.py
需要环境变量 SE_API_KEY / SE_MODEL（或 SILICONFLOW_API_KEY / SILICONFLOW_MODEL）。
"""
import asyncio

from se_agent import SEAgent, AgentConfig, RunOptions, create_siliconflow_model
from _render import render_run


def make(name: str, prompt: str) -> SEAgent:
    return SEAgent(AgentConfig(
        name=name, system_prompt=prompt, model=create_siliconflow_model(), max_steps=3,
    ))


async def demo_vars() -> None:
    """system_prompt 的 {{var}} 占位由 RunOptions.vars 替换。"""
    agent = make("tutor", "你是 {{subject}} 老师，只教 {{level}} 水平的学生，用一句话自我介绍。")
    run = agent.run("你好", RunOptions(vars={"subject": "Python", "level": "初学者"}))
    output = await render_run(run)
    result = await run
    assert result.status == "completed", result.error
    assert output.strip(), "vars 替换后应正常产出"
    print("== vars 替换：system prompt 已注入 subject/level ==\n")


async def demo_inject() -> None:
    """运行中插话：inject 在下一个安全点把 user 消息注入，引导模型改道。"""
    agent = make("writer", "你是写作助手。请分三段写一篇关于春天的短文，每段两句话。")
    run = agent.run("开始写作")
    await asyncio.sleep(1.5)
    run.inject("改变计划：只写一句话总结春天即可，立即结束。")
    result = await run
    assert result.status == "completed", result.error
    assert result.output.strip()
    print(f"== inject 插话后完成（{len(result.output)} 字符）==\n")


async def demo_abort() -> None:
    """abort 立即取消运行，终态 cancelled。"""
    agent = make("long", "你是作家。请写一篇 800 字的散文，主题：星空。")
    run = agent.run("开始")
    await asyncio.sleep(1.0)
    run.abort("演示取消")
    result = await run
    assert result.status == "cancelled", f"abort 后应为 cancelled，实际 {result.status}"
    print(f"== abort → status={result.status}（原因已传播）==\n")


async def demo_interrupt() -> None:
    """interrupt 请求在下一安全点暂停，终态 paused 或（已来不及）completed。"""
    agent = make("slow", "你是研究员。请详细列出 10 个 Python 冷知识，每个两句话。")
    run = agent.run("开始")
    await asyncio.sleep(1.0)
    run.interrupt("先暂停")
    result = await run
    assert result.status in ("paused", "completed"), result.error
    print(f"== interrupt → status={result.status}（安全点语义）==\n")


async def main() -> None:
    await demo_vars()
    await demo_inject()
    await demo_abort()
    await demo_interrupt()
    print("全部运行控制演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
