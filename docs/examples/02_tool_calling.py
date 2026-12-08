"""02 · 真实模型的工具调用闭环。

演示：模型调工具 → 工具执行 → 结果回填 → 模型生成最终答复。
search/read_file 是教学用本地数据工具，write_file 会写入 /tmp。
"""
import asyncio
from pathlib import Path

from se_agent import (
    AgentConfig,
    SEAgent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
    create_siliconflow_model,
    tool,
)


@tool
async def search(query: str) -> str:
    """在本地教学资料库中搜索。

    Args:
        query: 搜索关键词
    """
    return f"[本地资料] 关于 {query}：Python 3.13 支持改进的错误提示和类型系统特性。"


@tool
async def write_file(path: str, content: str) -> str:
    """将文本写入本地文件。

    Args:
        path: 目标文件路径
        content: 文件内容
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"已写入 {path}，{len(content)} 个字符"


@tool
async def read_file(path: str) -> str:
    """读取本地文本文件。

    Args:
        path: 文件路径
    """
    return Path(path).read_text(encoding="utf-8")


async def main():
    agent = SEAgent(AgentConfig(
        name="researcher",
        system_prompt=(
            "你是研究助手。按用户要求依次调用 search 和 write_file，"
            "不要虚构工具执行结果；完成后简要汇报实际结果。"
        ),
        model=create_siliconflow_model(),
        tools=[search, write_file, read_file],
        max_steps=10,
    ))

    run = agent.run(
        "请先搜索 Python 3.13 新特性，再把搜索到的资料摘要写入 /tmp/se_report.md。"
    )
    async for ev in run:
        if isinstance(ev, ToolCallStartedEvent):
            print(f"→ 调用工具: {ev.call.name} {ev.call.arguments}")
        elif isinstance(ev, ToolCallCompletedEvent):
            print(f"  ← 完成: {ev.result.get('content', '')[:120]}")

    result = await run
    print(f"\n最终: {result.output}")
    if result.status != "completed":
        raise RuntimeError(f"运行失败: {result.error}")


if __name__ == "__main__":
    asyncio.run(main())
