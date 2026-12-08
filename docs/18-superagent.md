# 18 · SuperAgent —— 事件驱动常驻调度

> SuperAgent 是 se-agent 最高阶的多 Agent 形态：一个常驻的调度器，接收外部事件（trigger），由 Router 研判、Worker 执行，支持票据管理、线程隔离、直通/复活。

## 概念

```
外部世界                    SuperAgent
   │                            │
   ├── trigger(用户消息) ──▶ gate 过滤 ──▶ 直通 / 复活 / 研判
   │                            │
   │                            ├─▶ Router Agent 研判（每个 thread 一次）
   │                            │     └─▶ 决策：accept / ignore
   │                            │
   │                            ├─▶ accept → 创建 ticket → 派发 Worker
   │                            │           └─▶ Worker 独立 run 执行
   │                            │
   │                            └─▶ 报告 → on_reply 回调
   │
   └── 关停/查询 ◀── stop / tickets / evals / replies
```

## 核心概念

| 概念 | 说明 |
|---|---|
| **Trigger** | 外部触发事件（用户消息、定时器、Webhook） |
| **Thread** | 逻辑线程（如同一聊天会话） |
| **Ticket** | 一次任务票据（运行中的工作单元） |
| **Router** | 常驻研判 Agent（每个 thread 串行） |
| **Worker** | 执行体 Agent（并发执行多个 ticket） |

## 快速上手

```python
from se_agent import SEAgent, AgentConfig, create_super_agent

router = SEAgent(AgentConfig(
    name="router",
    system_prompt="你是研判员，决定每个触发是否需要处理",
    model=model,
))

worker = SEAgent(AgentConfig(
    name="worker",
    system_prompt="你是执行体，完成具体任务",
    model=model,
    tools=[search, write_file],
))

sa = create_super_agent({
    "name": "my-super",
    "router": router,
    "worker": worker,
    "maxConcurrent": 4,
    "onReply": lambda reply: print(f"[回复] {reply}"),
})

# 提交触发
ack = sa.submit({
    "actor": "alice",
    "source": "web",
    "text": "帮我查一下 Python 3.13 的新特性",
    "threadKey": "chat-alice",
})
print(ack)   # {"trigger_id": "...", "status": "accepted", "disposition": "eval-queued"}

# 等待空闲
await sa.wait_idle()

# 查看票据
for t in sa.tickets():
    print(t["id"], t["status"], t["task"][:50])

# 关停
await sa.close()
```

## create_super_agent 选项

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | `str` | `"super-agent"` | 名称 |
| `router` | `SEAgent` | — | 研判 Agent（必填） |
| `worker` | `SEAgent` | — | 执行体 Agent（必填） |
| `maxConcurrent` | `int` | `4` | Worker 最大并发数 |
| `policy` | `dict` | `{}` | 策略（含 gate 过滤函数、version） |
| `onReply` | `async (reply) -> None` | `None` | 回复回调（ack/result/question/note） |
| `toReport` | `(result) -> report` | 内置 | 自定义 Worker 结果 → 报告映射 |

## submit() —— 提交触发

```python
ack = sa.submit({
    "id": "trg-1",            # 可选，缺省自动生成
    "actor": "alice",         # 谁触发
    "source": "slack",        # 来源
    "text": "帮我总结这篇文档",
    "threadKey": "chat-alice",# 线程 key
})
```

返回 disposition：
- `filtered`：被 gate 过滤
- `fanned-out`：直通到已有 ticket
- `resumed`：复活已结束的 ticket
- `eval-queued`：进入研判队列

## 触发路由策略

按优先级：

1. **Gate 过滤**：`policy.gate(trigger)` 返回 `False` 直接过滤
2. **直通**：该 thread 已有 running ticket → 通过 `run.inject` 投递
3. **复活**：explicit 触发 + 该 thread 有 ended ticket → 重新打开
4. **研判**：进入 Router 队列，由 Router Agent 决定 accept/ignore

## Gate 过滤

```python
def gate(trigger):
    # 只响应 @我 或 管理员
    if trigger.get("actor") == "admin":
        return "explicit"    # 强触发，可复活已结束 ticket
    if "@bot" in trigger["text"]:
        return True
    return False


sa = create_super_agent({
    # name / router / worker 等沿用上面的配置
    "policy": {"gate": gate, "version": "v1"},
})
```

## Ticket 生命周期

```
       accept
         │
         ▼
      running ──────┬──▶ completed (终态)
         │          ├──▶ dropped    (终态，无需处理)
         │          ├──▶ failed     (终态)
         │          ├──▶ stopped    (终态，外部 stop)
         │          └──▶ blocked    (等外部输入)
         │
   (新 trigger 注入) ──▶ 继续 running
```

## on_reply —— 回复回调

SuperAgent 通过 `on_reply` 把进展推给业务层：

```python
async def on_reply(reply):
    kind = reply["kind"]
    if kind == "ack":
        # 受理回执：已受理 #t-1：...
        await send_to_user(reply["threadKey"], reply["text"])
    elif kind == "result":
        # 完成结果
        await send_to_user(reply["threadKey"], reply["text"])
    elif kind == "question":
        # 需要更多信息
        await send_to_user(reply["threadKey"], reply["text"])
    elif kind == "note":
        # 备注（如失败/忽略）
        await send_to_user(reply["threadKey"], reply["text"])


# sa_options 包含 name / router / worker 等必填配置
sa = create_super_agent({**sa_options, "onReply": on_reply})
```

## 查询接口

```python
sa.tickets()   # 所有 ticket
sa.evals()     # Router 研判日志
sa.replies()   # 所有回复记录
sa.usage()     # Token 用量
```

## 停止 ticket

```python
sa.stop("t-1", reason="用户叫停")
# ticket 进入 ended，worker 收到 abort
```

## 完整示例：客服 SuperAgent

```python
import asyncio
from se_agent import SEAgent, AgentConfig, create_super_agent


async def main():
    # 研判员：只关心用户明确求助
    router = SEAgent(AgentConfig(
        name="router",
        system_prompt=(
            "你是客服调度员。判断用户消息是否需要回复：\n"
            "- 提问、求助 → accept（自包含描述任务）\n"
            "- 闲聊、感谢 → ignore"
        ),
        model=model,
    ))

    # 执行体：真正能办事
    worker = SEAgent(AgentConfig(
        name="worker",
        system_prompt="你是客服，专业、礼貌、解决问题",
        model=model,
        tools=[search_kb, create_ticket],
    ))

    async def send_to_user(thread_key, text):
        print(f"[{thread_key}] {text}")

    sa = create_super_agent({
        "name": "customer-service",
        "router": router,
        "worker": worker,
        "maxConcurrent": 8,
        "onReply": lambda r: send_to_user(r["threadKey"], r["text"]),
        "policy": {
            "gate": lambda t: "帮助" in t["text"] or "?" in t["text"],
        },
    })

    # 模拟用户消息
    sa.submit({"actor": "u1", "source": "web", "text": "如何重置密码？", "threadKey": "chat-u1"})
    sa.submit({"actor": "u2", "source": "web", "text": "今天天气不错", "threadKey": "chat-u2"})  # 会被 gate 过滤
    sa.submit({"actor": "u3", "source": "web", "text": "退款流程？", "threadKey": "chat-u3"})

    await sa.wait_idle()

    print(f"\n共 {len(sa.tickets())} 个 ticket")
    print(f"共 {len(sa.replies())} 条回复")

    await sa.close()


asyncio.run(main())
```

## 与 Team/Org 的区别

| 维度 | Team | Org | SuperAgent |
|---|---|---|---|
| 触发 | 一次性 run | 一次性 run | 持续 trigger 流 |
| 生命周期 | 单次执行 | 单次执行 | 常驻调度 |
| 状态 | 会议记录 | 委派记录 | ticket 集合 |
| 适用 | 头脑风暴 | 任务分派 | 事件驱动业务（客服、监控、自动化） |

下一篇：[19 · Foreign Agent —— 远程 Agent](./19-foreign-agent.md)
