"""13-observability 教程配套：EventBus 类订阅 + TraceRecorder + 实时指标收集。

运行：PYTHONPATH=项目根 python3 docs/examples/15_observability_demo.py
"""
import asyncio
import json
from collections import Counter

from se_agent import (
    SEAgent, AgentConfig, EventBusImpl, TraceRecorder,
    ToolCallCompletedEvent, LLMResponseEvent,
    create_siliconflow_model, tool,
)
from _render import StreamRenderer


class MetricsCollector:
    """只依赖事件类型：isinstance 收窄即得完整字段。"""

    def __init__(self) -> None:
        self.event_counts: Counter = Counter()
        self.tool_calls: list = []
        self.total_tokens = 0

    def attach(self, bus: EventBusImpl) -> None:
        bus.on(ToolCallCompletedEvent, self._on_tool_done)   # 按事件类订阅
        bus.on(LLMResponseEvent, self._on_llm_done)
        bus.on_any(self._count_all)                          # 全量兜底

    def _on_tool_done(self, ev) -> None:
        self.tool_calls.append({
            "run": ev.run_id,
            "tool": ev.result.get("name"),
            "state": ev.result.get("state"),
        })

    def _on_llm_done(self, ev) -> None:
        usage = getattr(ev, "usage", None)
        if usage:
            self.total_tokens += getattr(usage, "total_tokens", 0) or 0

    def _count_all(self, ev) -> None:
        self.event_counts[ev.type] += 1

    def report(self) -> None:
        print("== 事件分布 ==")
        for t, n in self.event_counts.most_common():
            print(f"   {t}: {n}")
        print(f"== 工具调用：{self.tool_calls}")
        print(f"== LLM tokens 总计：{self.total_tokens}")


@tool
async def echo(text: str) -> str:
    """回显输入。"""
    return f"echo:{text}"


async def main() -> None:
    bus = EventBusImpl()
    metrics = MetricsCollector()
    metrics.attach(bus)

    recorder = TraceRecorder()
    recorder.attach(bus)                 # 同一条总线可挂多个观察者，异常互相隔离

    agent = SEAgent(AgentConfig(
        name="monitored",
        system_prompt="你是助手。必须调用 echo 工具处理输入，然后简短总结。",
        model=create_siliconflow_model(),
        tools=[echo],
        event_bus=bus,
        max_steps=3,
    ))

    renderer = StreamRenderer()
    run = agent.run("请处理：hello-observability")
    async for ev in run:
        renderer.feed(ev)
    renderer.close()
    result = await run
    assert result.status == "completed", result.error

    metrics.report()

    trace_file = "/tmp/se-demo-trace.json"
    recorder.dump(trace_file)
    with open(trace_file) as f:
        trace = json.load(f)
    assert trace["count"] > 0 and len(trace["events"]) == trace["count"]
    types = {e["type"] for e in trace["events"]}
    assert "tool_call_completed" in types and "run_completed" in types, types
    print(f"\n== trace 已导出：{trace_file}（{trace['count']} 个事件）")
    print("可观测性演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
