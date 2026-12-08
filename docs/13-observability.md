# 13 · 可观测性

> se-agent 内置 Logger、EventBus、TraceRecorder 三件套，覆盖日志、事件订阅、链路追踪。

## Logger —— 日志

### 默认：ConsoleLogger

```python
from se_agent import ConsoleLogger

logger = ConsoleLogger(level="debug")   # debug | info | warn | error | silent

logger.debug("调试信息", {"key": "value"})
logger.info("普通信息")
logger.warn("警告")
logger.error("错误", {"error": str(e)})
```

输出：

```
[2026-12-03T10:00:00] [DEBUG] 调试信息 {"key": "value"}
[2026-12-03T10:00:01] [INFO] 普通信息
[2026-12-03T10:00:02] [WARN] 警告
[2026-12-03T10:00:03] [ERROR] 错误 {"error": "..."}
```

### 通过环境变量控制

```bash
export AGENT_LOG_LEVEL=debug
```

```python
logger = ConsoleLogger()   # 自动读环境变量
```

### SilentLogger —— 测试用

```python
from se_agent import silentLogger

agent = SEAgent(AgentConfig(..., logger=silentLogger))   # 不输出
```

### 自定义 Logger

实现 4 个方法即可：

```python
class JsonLogger:
    def debug(self, msg, meta=None): self._emit("debug", msg, meta)
    def info(self, msg, meta=None): self._emit("info", msg, meta)
    def warn(self, msg, meta=None): self._emit("warn", msg, meta)
    def error(self, msg, meta=None): self._emit("error", msg, meta)

    def _emit(self, level, msg, meta):
        print(json.dumps({"level": level, "msg": msg, "meta": meta}))
```

## EventBus —— 事件总线

订阅任意事件类型，全局监听：

```python
from se_agent import EventBusImpl, ToolCallCompletedEvent

bus = EventBusImpl(logger=ConsoleLogger())

# 按事件类订阅（推荐，handler 收到具体事件实例）
off1 = bus.on(ToolCallCompletedEvent, lambda e: print(f"工具 {e.result['name']} 完成"))

# 监听全部
off2 = bus.on_any(lambda e: print(f"[{e.type}]"))

# 取消订阅
off1()
off2()
```

### 接到 Agent

```python
agent = SEAgent(AgentConfig(..., event_bus=bus))
```

之后所有 run 事件都会同步推到 bus。

### 异常隔离

单个 handler 抛异常不影响其他 handler 和主流程：

```python
bus.on(ToolCallCompletedEvent, lambda e: 1/0)   # 抛 ZeroDivisionError
bus.on(ToolCallCompletedEvent, lambda e: print("我还会执行"))
```

异常会被记录到 logger（如果传了）。

### 非致命告警事件（memory / persistence）

记忆落账失败、持久化失败不阻断 run，但有三重可观测出口（错误不中断循环原则）：

```python
from se_agent import MemoryWarningEvent, PersistenceWarningEvent, MemoryCompactedEvent

bus.on(MemoryCompactedEvent, lambda e: print(f"记忆压缩 {e.before}→{e.after}"))
bus.on(MemoryWarningEvent, lambda e: alert(f"记忆落账失败: {e.error}"))
bus.on(PersistenceWarningEvent, lambda e: alert(f"持久化失败: {e.error}"))
```

同一失败也随 `AgentRunResult.warnings`（结构化 `RunWarning`）透出，按 `kind` 过滤即可：

```python
result = await run
for w in result.warnings or []:
    if w["kind"] == "persistence":
        print("该 run 未落盘：", w["message"])
```

## TraceRecorder —— 链路追踪

收集全部事件，导出 JSON 供分析：

```python
from se_agent import EventBusImpl, TraceRecorder

bus = EventBusImpl()
recorder = TraceRecorder()
recorder.attach(bus)

agent = SEAgent(AgentConfig(..., event_bus=bus))

# 跑几个 run
await agent.run("任务1")
await agent.run("任务2")

# 导出
recorder.dump("/tmp/trace.json")
print(f"共 {len(recorder.all())} 个事件")
```

导出格式：

```json
{
  "recordedAt": "2026-12-03T10:00:00Z",
  "count": 42,
  "events": [
    {"type": "run_started", "run_id": "...", "ts": 1234.5, ...},
    {"type": "llm_text_delta", "delta": "Hello", ...},
    ...
  ]
}
```

## 完整示例：监控面板

```python
import asyncio
from collections import Counter
from se_agent import (
    SEAgent, AgentConfig, EventBusImpl, TraceRecorder, ConsoleLogger,
    ToolCallCompletedEvent, LLMResponseEvent,
)


class MetricsCollector:
    def __init__(self):
        self.event_counts = Counter()
        self.tool_calls = []
        self.llm_usage = []

    def attach(self, bus):
        bus.on_any(self._on_event)

    def _on_event(self, ev):
        self.event_counts[ev.type] += 1
        if isinstance(ev, ToolCallCompletedEvent):
            self.tool_calls.append({
                "run": ev.run_id,
                "tool": ev.result["name"],
                "state": ev.result["state"],
            })
        if isinstance(ev, LLMResponseEvent) and ev.usage:
            self.llm_usage.append({
                "run": ev.run_id,
                "tokens": ev.usage.total_tokens,
            })

    def report(self):
        print("=== 事件分布 ===")
        for t, n in self.event_counts.most_common():
            print(f"  {t}: {n}")
        print(f"\n=== 工具调用 ===")
        for c in self.tool_calls:
            print(f"  {c['tool']}: {c['state']}")
        print(f"\n=== Token 使用 ===")
        total = sum(u["tokens"] for u in self.llm_usage)
        print(f"  总计: {total}")


async def main():
    bus = EventBusImpl()
    metrics = MetricsCollector()
    metrics.attach(bus)

    recorder = TraceRecorder()
    recorder.attach(bus)

    agent = SEAgent(AgentConfig(..., event_bus=bus))

    for i in range(5):
        await agent.run(f"任务 {i}")

    metrics.report()
    recorder.dump("/tmp/trace.json")


asyncio.run(main())
```

## 与外部监控系统对接

### Prometheus

```python
from prometheus_client import Counter, Histogram

run_counter = Counter("se_agent_runs_total", "Total runs", ["agent", "status"])
llm_tokens = Counter("se_agent_llm_tokens_total", "LLM tokens", ["agent"])
tool_duration = Histogram("se_agent_tool_seconds", "Tool duration", ["tool"])


def attach_prometheus(bus):
    def on_completed(ev):
        run_counter.labels(agent=ev.agent_name, status="completed").inc()
        if ev.usage:
            llm_tokens.labels(agent=ev.agent_name).inc(ev.usage.total_tokens)

    bus.on(RunCompletedEvent, on_completed)
```

### OpenTelemetry

```python
from opentelemetry import trace

tracer = trace.get_tracer("se-agent")


def attach_otel(bus):
    def on_started(ev):
        span = tracer.start_span(f"run.{ev.agent_name}")
        span.set_attribute("run_id", ev.run_id)

    def on_completed(ev):
        # 关闭 span ...
        pass

    bus.on(RunStartedEvent, on_started)
    bus.on(RunCompletedEvent, on_completed)
```

## 最佳实践

| 需求 | 用 |
|---|---|
| 调试时看细节 | `ConsoleLogger(level="debug")` |
| 生产环境静默 | `silentLogger` 或自定义 JSON logger |
| 全局监控 | EventBus + 自定义 handler |
| 问题回溯 | TraceRecorder 定期 dump |
| 实时告警 | EventBus 监听 `run_failed` |

下一篇：[14 · 编排策略](./14-strategy.md)
