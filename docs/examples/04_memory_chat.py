"""04 · 真实模型 + MemoryMiddleware：验证同 session 记忆与 session 隔离（一切皆中间件）。"""
import asyncio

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
    r1 = await agent.run("我叫张三。", RunOptions(session_id=sid))
    print(f"AI: {r1.output}\n")

    print("User: 我叫什么？")
    r2 = await agent.run("我叫什么？", RunOptions(session_id=sid))
    print(f"AI: {r2.output}\n")
    if "张三" not in (r2.output or ""):
        raise AssertionError(f"同 session 未记住名字: {r2.output}")

    print("--- 不同 session ---")
    r3 = await agent.run("我叫什么？", RunOptions(session_id="user-99"))
    print(f"AI (user-99): {r3.output}")


if __name__ == "__main__":
    asyncio.run(main())
