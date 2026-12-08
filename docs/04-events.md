# 04 · 事件体系（23 类）

> se-agent 是**事件驱动**的。每次 run 期间，Runner 会连续发射 23 类事件，描述执行全过程。
> 事件用于：流式 UI、日志、监控、计费、调试、审计。

## 订阅方式

### 方式一：消费 run 句柄

```python
run = agent.run("你好")
async for ev in run:
    handle_event(ev)
result = await run
```

### 方式二：EventBus 全局订阅

```python
from se_agent import EventBusImpl, ToolCallCompletedEvent

bus = EventBusImpl()
bus.on(ToolCallCompletedEvent, lambda e: print(f"tool done: {e.result}"))
bus.on_any(lambda e: log_to_somewhere(e))

agent = SEAgent(AgentConfig(..., event_bus=bus))
```

**两种方式是同步的**：每次 emit 都会先推给 bus，再入队给 async iterator。

## 事件基座字段

所有事件都有：

```python
ev.ts            # float，秒级时间戳
ev.run_id        # 当前 run id
ev.parent_run_id # 父 run id（嵌套场景）
ev.agent_name    # Agent 名
ev.session_id    # 会话 id
ev.type          # 事件类型字符串
```

## 23 类事件全表

| # | type | 关键字段 | 触发时机 |
|---|---|---|---|
| 1 | `run_started` | `input: str` | run 开始 |
| 2 | `step_started` | `step: int` | 进入新步 |
| 3 | `llm_request` | `step, model, tool_names: list[str]` | 调用模型前 |
| 4 | `llm_reasoning_delta` | `step, delta: str` | 思考链增量 |
| 5 | `llm_text_delta` | `step, delta: str` | 文本增量 |
| 6 | `llm_response` | `step, message, finish_reason, usage?` | 模型响应完成 |
| 7 | `tool_approval_required` | `step, calls: list[ToolCall]` | 需要人工决策 |
| 8 | `tool_call_started` | `step, call: ToolCall` | 工具开始执行 |
| 9 | `tool_result_delta` | `step, call_id, name, delta: str` | 工具流式增量 |
| 10 | `tool_call_completed` | `step, result: ToolResult, background?: bool` | 工具执行完毕 |
| 11 | `run_paused` | `reason?: str, pending?: list[ToolCall]` | run 挂起 |
| 12 | `run_resumed` | `resume_data: dict` | run 恢复 |
| 13 | `external_input_required` | `step, id, payload?, persist: bool` | 等待外部输入（任意点挂起） |
| 14 | `message_injected` | `step, message: ChatMessage, mode` | 插话已注入 |
| 15 | `step_completed` | `step: int` | 步结束 |
| 16 | `heartbeat` | `step: int` | 心跳（保活） |
| 17 | `run_completed` | `output: str, steps: int, usage?` | run 完成 |
| 18 | `run_failed` | `error: ErrorSummary {name, message, status?, retryable?, body?}` | run 失败 |
| 19 | `run_cancelled` | `reason?: str` | run 被取消 |
| 20 | `memory_compacted` | `before, after, removed: int, summarized: bool` | 记忆压缩完成 |
| 21 | `memory_warning` | `phase, error: str` | 记忆落账失败（非致命） |
| 22 | `persistence_warning` | `phase, error: str` | 持久化失败（非致命） |
| 23 | `custom` | `name: str, payload: Any` | 自定义事件（逃生舱） |

每个事件还带 `seq`（run 内从 1 单调递增的序号）：配合 `run.from_seq(seq)` 断点重放
（溢出磁盘日志的 seq 也能重放）。

## 完整事件示例

### 简单 run（无工具）

```
run_started(input="你好")
step_started(step=0)
llm_request(step=0, model="gpt-4o-mini", tool_names=[])
llm_text_delta(step=0, delta="你")
llm_text_delta(step=0, delta="好")
llm_text_delta(step=0, delta="！")
llm_response(step=0, finish_reason="stop")
step_completed(step=0)
run_completed(output="你好！", steps=1, usage=...)
```

### 工具调用 run

```
run_started
step_started(step=0)
llm_request(step=0, tool_names=["echo"])
llm_response(step=0, finish_reason="tool_calls")
tool_call_started(step=0, call={name:"echo",...})
tool_call_completed(step=0, result={...})
step_completed(step=0)
step_started(step=1)
llm_request(step=1, ...)
llm_text_delta(...)
llm_response(step=1, finish_reason="stop")
step_completed(step=1)
run_completed(output="...")
```

## isinstance 判别（推荐）

```python
from se_agent import (
    RunStartedEvent, TextDeltaEvent,
    ToolCallCompletedEvent, RunCompletedEvent,
)


async for ev in run:
    if isinstance(ev, RunStartedEvent):
        print(f"开始处理：{ev.input}")
    elif isinstance(ev, TextDeltaEvent):
        print(ev.delta, end="", flush=True)
    elif isinstance(ev, ToolCallCompletedEvent):
        print(f"\n工具 {ev.result['name']} 完成")
    elif isinstance(ev, RunCompletedEvent):
        print(f"\n完成，共 {ev.steps} 步")
```

## 事件 → dict

`to_event` 工厂用于从 seed 构造事件实例；反向序列化用 `TraceRecorder._event_to_dict` 或自己拼：

```python
def event_to_dict(ev):
    return {
        "type": ev.type, "ts": ev.ts, "run_id": ev.run_id,
        "session_id": ev.session_id, "agent_name": ev.agent_name,
        **{k: v for k, v in ev.__dict__.items() if not k.startswith("_")},
    }
```

## 自定义事件（逃生舱）

工具/策略内部可发射自定义事件：

```python
async def my_tool_execute(args, ctx):
    ctx.run.emit("task_progress", {"step": 1, "pct": 50})
    return "ok"
```

消费：

```python
from se_agent import SECustomEvent

async for ev in run:
    if isinstance(ev, SECustomEvent) and ev.name == "task_progress":
        print(f"进度 {ev.payload['pct']}%")
```

## 心跳

`heartbeat_interval` 控制静默期保活。默认 15s：

```python
agent = SEAgent(AgentConfig(..., heartbeat_interval=5))  # 5s
```

心跳期间 step 不变，主要用于：
- 流式 UI 显示"仍在思考"
- 长任务期间保持 SSE 连接
- 检测 run 假死

下一篇：[05 · 主循环控制](./05-control.md)
