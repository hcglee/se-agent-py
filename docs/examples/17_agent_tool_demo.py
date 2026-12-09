"""15-agent-tool 教程配套：子 Agent 嵌套——create_agent_tool 把 Agent 变成工具。

运行：PYTHONPATH=项目根 python3 docs/examples/17_agent_tool_demo.py
"""
import asyncio

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent,
    create_siliconflow_model, create_agent_tool, tool,
)
from _render import StreamRenderer

# 本地知识库（演示用确定性数据源）
_KB = {
    "python 3.13": "Python 3.13 引入了实验性 free-threaded（自由线程/无 GIL）模式与改进的 REPL。",
    "pydantic": "Pydantic v2 的核心用 Rust 重写（pydantic-core），校验性能大幅提升。",
}


@tool
async def search_kb(query: str) -> str:
    """在知识库中检索资料。"""
    q = query.lower()
    for key, fact in _KB.items():
        if key in q or q in key:
            return fact
    return "知识库中没有找到相关资料。"


async def main() -> None:
    # 子 Agent：专精知识库检索（独立 run、独立 session_id、可有自己的工具）
    researcher = SEAgent(AgentConfig(
        name="researcher",
        system_prompt="你是检索专员。收到任务后调用 search_kb 检索，然后用一句话汇报事实。",
        model=create_siliconflow_model(),
        tools=[search_kb],
        max_steps=3,
    ))

    # 包装成主 Agent 的工具：默认名 delegate_to_researcher
    delegate = create_agent_tool(
        agent=researcher,
        description="把检索任务委派给 researcher（能访问知识库）",
    )

    editor = SEAgent(AgentConfig(
        name="editor",
        system_prompt=(
            "你是主编。写任何内容前必须先调用 delegate_to_researcher 完成事实检索，"
            "再基于检索结果输出最终段落。不要自己编造事实。"
        ),
        model=create_siliconflow_model(),
        tools=[delegate],
        max_steps=4,
    ))

    delegated = []
    renderer = StreamRenderer()
    run = editor.run("写一段介绍 Python 3.13 新特性的话（保留英文术语原词）")
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent) and ev.result.get("name") == "delegate_to_researcher":
            delegated.append(ev.result.get("state"))
            # 子 Agent 汇报可能转译措辞——按不绑模型措辞原则断言事实要素
            content = str(ev.result.get("content", ""))
            assert "3.13" in content, f"子 Agent 应带回检索事实，实际：{content!r}"
        renderer.feed(ev)
    renderer.close()
    result = await run

    assert result.status == "completed", result.error
    assert delegated == ["success"], delegated
    assert "3.13" in result.output, "主 Agent 输出应包含子 Agent 检索到的事实"
    print(f"\n== 委派链：editor → delegate_to_researcher（{delegated[0]}）→ 事实已进入最终输出")
    print("子 Agent 嵌套演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
