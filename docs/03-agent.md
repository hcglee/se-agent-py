# 03 · SEAgent —— Agent 主入口

> `SEAgent` 把模型、工具、记忆、中间件、策略组装成可运行的智能体。一切从这里开始。

## 构造

```python
from se_agent import SEAgent, AgentConfig

agent = SEAgent(AgentConfig(
    name="assistant",                  # 必填：Agent 名（事件中标识）
    system_prompt="你是 helpful AI",   # 必填：系统提示
    model=model,                       # 必填：Model 对象
    tools=[...],                       # 工具列表
    middleware=[...],                  # 中间件列表（记忆/技能/后台任务/todo/知识库/护栏/压缩/重试都挂这里）
    strategy=None,                     # 默认 ReActStrategy
    logger=None,                       # 默认 ConsoleLogger
    event_bus=None,                    # EventBusImpl
    store=None,                        # SessionStore
))
```

## AgentConfig 完整字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | `str` | — | Agent 名 |
| `system_prompt` | `str` | — | 系统提示（`{{var}}` 占位可被 RunOptions.vars 替换） |
| `model` | `Model` | — | 模型对象 |
| `tools` | `list[Tool]` | `None` | 工具列表 |
| `memory` | `Memory` | `None` | 记忆模块 |
| `skills` | `list[Skill]` | `None` | 技能列表（自动加 load_skill 工具） |
| `middleware` | `list[AgentMiddleware]` | `None` | 中间件链 |
| `strategy` | `OrchestrationStrategy \| callable` | `ReActStrategy` | 编排策略 |
| `logger` | `Logger` | `ConsoleLogger` | 日志 |
| `event_bus` | `EventBus` | `None` | 事件总线（run 内事件会同步推到这里） |
| `store` | `SessionStore` | `None` | 持久化 |
| `max_steps` | `int` | `10` | 最大步数 |
| `stream` | `bool` | `True` | 是否流式调用模型 |
| `temperature` | `float` | `None` | 默认温度 |
| `provider_options` | `dict` | `None` | 厂商扩展参数 |
| `parallel_tool_calls` | `bool` | `False` | 工具并发执行开关 |
| `on_max_steps` | `"fail" \| "force_answer"` | `"fail"` | 达上限时：报错 or 强制给答复 |
| `heartbeat_interval` | `int` | `15` | 心跳秒数（0 关闭） |
| `max_buffered` | `int` | `2000` | 事件缓冲上限（0 = 无界；超限丢最旧 text_delta 或溢出落盘） |
| `serialize_same_session` | `bool` | `False` | 同一会话串行排队 |
| `event_spill_dir` | `str \| None` | `"default"` | 事件溢出落盘目录（None 关闭；"default" 用系统临时目录） |

> 一切皆中间件：内置扩展（记忆/技能/后台任务/todo/知识库/护栏/压缩/重试）统一构造
> `XxxMiddleware(...)` 放进 `middleware` 显式挂载；没有 `memory`/`skills`/
> `background_tasks` 配置糖。

## run() —— 启动一次运行

```python
run = agent.run("你好", RunOptions(
    session_id="user-123",     # 同 session 共享记忆
    user_id="user-123",
    depth=0,                   # 嵌套深度（子 agent > 0）
    stream=True,               # 覆盖 config.stream
    vars={"topic": "Python"},  # 替换 system_prompt 中 {{topic}}
    context={"k": "v"},        # 业务侧自由上下文
    schema={...},              # 结构化输出 schema（见 11）
    parallel_tool_calls=True,  # run 级覆盖
    provider_options={...},
    temperature=0.3,
    max_tokens=1024,
    heartbeat_interval=5,
))
```

`run()` 返回 `AgentRun` 句柄。

## AgentRun —— 运行句柄

`AgentRun` 同时支持两种消费方式：

### 1. 流式消费（事件驱动）

```python
from se_agent import TextDeltaEvent

async for ev in run:
    print(ev.type, ev.run_id)  # type 仅用于日志展示
    if isinstance(ev, TextDeltaEvent):
        print(ev.delta, end="", flush=True)
```

### 2. await 等结果

```python
result = await run
print(result.status, result.output, result.usage)
```

也可以同时：先 `async for` 消费，再 `await` 拿终值。

### 3. 控制方法

```python
run.run_id                  # 本次 run 的 uuid
run.abort("原因")           # 取消运行
run.interrupt("暂停")       # 下一安全点暂停（paused）
run.inject("追加指令")      # 插话，下轮 step 开始时注入 user 消息
run.resume("susp-id", data) # 恢复挂起点
```

## AgentRunResult 字段

```python
result.run_id              # run id
result.status              # completed | failed | cancelled | paused | max_steps
result.output              # 最终文本输出（completed 时有）
result.structured_output   # 结构化输出（schema 模式时）
result.error               # 异常（failed 时）
result.steps               # 实际执行步数
result.usage               # TokenUsage：prompt_tokens / completion_tokens / total_tokens
```

## 动态注册工具

```python
agent.register_tool(new_tool)
print(agent.tools.list())       # 当前所有工具
```

## 后台任务管理

挂载 `BackgroundTaskMiddleware` 后可用（给 UI 观测/控制用，不经过模型）：

```python
for t in agent.list_background_tasks():
    print(t.id, t.name, t.status)

agent.cancel_background_task("bg-xxx", "手动停止")
```

## 系统提示变量替换

```python
agent = SEAgent(AgentConfig(
    name="tutor",
    system_prompt="你是 {{subject}} 老师，教 {{level}} 学生。",
    model=model,
))

run = agent.run("...", RunOptions(
    vars={"subject": "Python", "level": "初学者"},
))
# 实际 system: "你是 Python 老师，教 初学者 学生。"
```

## 完整示例：全副武装的 Agent

```python
import asyncio
from se_agent import (
    SEAgent, AgentConfig, RunOptions,
    create_model, ModelOptions, tool,
    MemoryMiddleware, JsonFileStore,
    GuardrailMiddleware,
    EventBusImpl, TraceRecorder,
)


@tool
async def echo(text: str) -> str:
    """回显输入。"""
    return text


async def main():
    model = create_model(ModelOptions(base_url="...", api_key="...", model="gpt-4o-mini"))

    bus = EventBusImpl()
    recorder = TraceRecorder()
    recorder.attach(bus)

    agent = SEAgent(AgentConfig(
        name="full",
        system_prompt="你是全能助手，主题：{{topic}}",
        model=model,
        tools=[echo],
        store=JsonFileStore("/tmp/store"),
        event_bus=bus,
        middleware=[
            MemoryMiddleware({"store": JsonFileStore("/tmp/store")}),
            GuardrailMiddleware(),
        ],
        max_steps=8,
        stream=True,
    ))

    run = agent.run("hello", RunOptions(session_id="demo", vars={"topic": "AI"}))
    result = await run
    print(result.output)
    recorder.dump("/tmp/trace.json")


asyncio.run(main())
```

下一篇：[04 · 事件体系（23 类）](./04-events.md)
