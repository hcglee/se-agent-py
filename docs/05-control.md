# 05 · 主循环控制

> run 启动后，可通过 `AgentRun` 句柄进行 abort / interrupt / inject / resume 控制。

## 四种控制方式

| 方法 | 行为 | 终态 |
|---|---|---|
| `abort(reason)` | 立即取消，撤销所有进行中的工作 | `cancelled` |
| `interrupt(reason)` | 在**下一个安全点**暂停，可恢复 | `paused` |
| `inject(content)` | 不中断，下轮 step 前插入 user 消息 | 继续运行 |
| `resume(id, data)` | 恢复挂起点 | 继续运行 |

## abort —— 取消

```python
run = agent.run("...")
await asyncio.sleep(0.1)
run.abort("用户点取消")
result = await run
assert result.status == "cancelled"
```

特点：
- 立刻取消 Future（asyncio.Task.cancel）
- 任何进行中的 tool 都会被中断
- 触发 `run_cancelled` 事件

## interrupt —— 中断

比 abort 温和：等当前步跑完，下一轮开始前检查到 interrupt 标记，进入 `paused` 态：

```python
run = agent.run("长任务...")
await asyncio.sleep(0.5)
run.interrupt("暂停")
result = await run
assert result.status == "paused"

# 之后用 resume 或重新 run
```

区别：
- abort：立即取消，不保存中间状态用于恢复
- interrupt：把 `state.status = "paused"`，state.messages 保留可恢复

## inject —— 插话（不中断）

不打断当前执行，下一轮 step 开始时把内容作为 user 消息注入：

```python
run = agent.run("写一篇文章")
await asyncio.sleep(0.5)
run.inject("请增加一段总结")   # 不停止当前工具/思考
# 当前 step 完成后，下一轮开头会有：
#   {role: "user", content: "请增加一段总结"}
```

事件：`message_injected(step, message, mode="inject")`。

## resume —— 恢复挂起点

配合工具的 `ctx.suspend(...)` 使用。

### 工具内 suspend

```python
from se_agent import ExternalInputRequiredEvent, tool


@tool
async def approve(action: str, ctx=None) -> str:
    """执行需要审批的操作。"""
    # 挂起等外部审批
    decision = await ctx.suspend({"action": action})
    # 恢复后 decision 就是外部回传的数据
    return f"决策：{decision}"
```

执行流程：
1. 工具调用 `ctx.suspend(payload)`；工具场景的挂起点 ID 默认就是 `ctx.call_id`
2. Runner 发出 `external_input_required` 事件，run 等待外部输入
3. 业务侧拿到事件，引导用户操作
4. 业务侧调用 `run.resume(ev.id, {"approved": True})`
5. 工具函数从挂起点恢复，继续执行

### persist 模式

```python
decision = await ctx.suspend(
    {"action": "approve"},
    {"id": "approval-001", "persist": True},  # 可跨进程恢复
)
```

- `persist=False`（默认）：进程内 Future 等待
- `persist=True`：抛出 `PauseSignal`，run 进入 `paused` 终态并记录挂起批次；配置
  `AgentConfig.store` 后落盘，进程重启后 `agent.resume_run(session_id, resume_data)` 跨进程恢复

## from_seq —— 断点重放

每个事件带 run 内单调递增的 `seq`。消费端可从任意 seq 重放（溢出磁盘日志的 seq 也能
重放）——配合事件缓冲上限（`AgentConfig.max_buffered`）与溢出落盘
（`event_spill_dir`），UI 断线重连、下游崩溃恢复都不丢事件：

```python
run = agent.run("长任务")
async for ev in run:
    if isinstance(ev, TextDeltaEvent):
        save_cursor(ev.seq)          # 记录已消费位置

# 断线重连：从上次位置继续
run2 = agent.run("长任务")
async for ev in run2.from_seq(last_cursor + 1):
    ...
```

配置了 `event_spill_dir` 时零丢弃（默认系统临时目录）；未配置时超限丢最旧的
`llm_text_delta` 并 warn 一次。

## 完整示例：长任务 + 取消

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, tool


@tool
async def slow(ctx=None) -> str:
    """执行可持续取消的慢任务。"""
    for i in range(100):
        if ctx.signal.cancelled:
            return "已取消"
        await asyncio.sleep(0.1)
    return "完成"

agent = SEAgent(AgentConfig(
    name="demo", system_prompt="...", model=model, tools=[slow],
))


async def main():
    run = agent.run("执行慢任务")
    asyncio.create_task(_cancel_later(run))
    result = await run
    print(result.status)   # cancelled


async def _cancel_later(run):
    await asyncio.sleep(1)
    run.abort("用户取消")


asyncio.run(main())
```

## 完整示例：HITL 审批

```python
from se_agent import ExternalInputRequiredEvent, tool


@tool
async def sensitive_action(action: str, amount: float, ctx=None) -> str:
    """执行敏感操作。"""
    # 工具内挂起，等审批
    decision = await ctx.suspend({"action": action, "amount": amount})
    if decision.get("approved"):
        return f"已执行：{action}"
    return "用户拒绝"


async def main():
    run = agent.run("转账 100 元")
    async for ev in run:
        if isinstance(ev, ExternalInputRequiredEvent):
            # 引导用户
            approved = input(f"批准 {ev.payload}? y/n: ") == "y"
            run.resume(ev.id, {"approved": approved})
    result = await run
    print(result.output)
```

## 取消传播

嵌套场景（create_agent_tool / Team / Org）下，父 run 的 abort 会传递给子 run：

```python
# create_agent_tool 会把 ctx.signal 透传给子 agent.run
run = agent.run(..., opts=RunOptions(signal=ctx.signal, depth=ctx.run.depth + 1))
```

## 最佳实践

| 场景 | 用哪个 |
|---|---|
| 用户主动停止 | `abort` |
| 暂时挂起等外部输入 | 工具内 `suspend` + `resume` |
| 长任务进度反馈 | 工具内 `ctx.run.emit("progress", ...)` |
| 用户中途补充上下文 | `inject` |
| 需要重启进程也能恢复 | `suspend(payload, {"persist": True})` + JsonFileStore |

下一篇：[06 · 审批（HITL）](./06-approval.md)
