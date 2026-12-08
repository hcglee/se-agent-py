"""03 · 真实模型事件流：isinstance、EventBus 与 TraceRecorder。"""
import asyncio
from collections import Counter

from _render import render_run
from se_agent import (
    AgentConfig,
    EventBusImpl,
    RunOptions,
    SEAgent,
    ToolCallCompletedEvent,
    TraceRecorder,
    create_siliconflow_model,
    tool,
)


@tool
async def echo(text: str) -> str:
    """回显输入。

    Args:
        text: 要回显的文本
    """
    return f"echo: {text}"


async def main():
    bus = EventBusImpl()
    recorder = TraceRecorder()
    recorder.attach(bus)

    counter = Counter()
    bus.on_any(lambda ev: counter.update([ev.type]))
    bus.on(ToolCallCompletedEvent, lambda ev: print(f"  [bus] 工具 {ev.result['name']} 完成"))

    agent = SEAgent(AgentConfig(
        name="events-demo",
        system_prompt="你是工具助手。请调用 echo，并根据返回值简短回答。",
        model=create_siliconflow_model(),
        tools=[echo],
        event_bus=bus,
    ))

    run = agent.run("请调用 echo，text 设为 hi。", RunOptions(session_id="real-events"))
    await render_run(run)               # 控制台渲染事件流
    result = await run
    if result.status != "completed":
        raise RuntimeError(f"运行失败: {result.error}")

    print("\n=== 事件统计 ===")
    for event_type, count in counter.most_common():
        print(f"  {event_type}: {count}")

    recorder.dump("/tmp/se_trace.json")
    print(f"\n=== Trace 已导出 /tmp/se_trace.json ({len(recorder.all())} 个事件) ===")


if __name__ == "__main__":
    asyncio.run(main())
