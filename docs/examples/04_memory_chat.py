"""04 · 真实模型 + MemoryMiddleware：验证同 session 记忆与 session 隔离（一切皆中间件）。"""
import asyncio

from _render import render_run
from se_agent import AgentConfig, MemoryMiddleware, RunOptions, SEAgent, create_siliconflow_model


async def main():
    memory = MemoryMiddleware()
    agent = SEAgent(AgentConfig(
        name="chat",
        system_prompt="你是聊天助手。回答名字问题时只依据对话历史；不知道就明确说不知道。",
        model=create_siliconflow_model(),
        middleware=[memory],
    ))

    sid = "user-42"
    print("User: 我叫张三")
    r1_run = agent.run("我叫张三。", RunOptions(session_id=sid))
    await render_run(r1_run)
    r1 = await r1_run
    print("\n")

    print("User: 我叫什么？")
    r2_run = agent.run("我叫什么？", RunOptions(session_id=sid))
    await render_run(r2_run)
    r2 = await r2_run
    print("\n")
    if "张三" not in (r2.output or ""):
        raise AssertionError(f"同 session 未记住名字: {r2.output}")

    print("--- 不同 session ---")
    print("User: 我叫什么？")
    r3_run = agent.run("我叫什么？", RunOptions(session_id="user-99"))
    await render_run(r3_run)
    r3 = await r3_run
    print("\n")


if __name__ == "__main__":
    asyncio.run(main())
