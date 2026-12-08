# 12 · 持久化

> se-agent 提供 `SessionStore` 协议和 `JsonFileStore` 参考实现。**配置 `AgentConfig.store`
> 后 Runner 每执行一步自动持久化一次 run 记录**；记忆历史经 `MemoryMiddleware` 的 store
> 背书落盘。生产环境可换成 Redis/PostgreSQL。

## SessionStore 协议

```python
class SessionStore(Protocol):
    async def save(self, patch: dict) -> None: ...
    async def load(self, session_id: str) -> dict | None: ...
    async def list(self) -> list[dict]: ...
    async def delete_run(self, session_id: str, run_id: str) -> None: ...
    async def delete(self, session_id: str) -> None: ...
```

保存语义为**按 key 合并 patch**（防同会话多 run 并发写互相覆盖）：`messages` 存在则整体
替换；`runs` 按 runId 合并（patch 键 camelCase 对齐 TS：`sessionId`/`updatedAt`/
`messages`/`runs`）。

## JsonFileStore —— 文件存储（每 run 一文件）

```python
from se_agent import JsonFileStore

store = JsonFileStore("/tmp/se-store")   # 传目录（会话文件 + runs/ 子目录）
```

存储布局——会话记忆与 run 记录分置，各自独立增量写：

```
/tmp/se-store/
├── <enc(sessionId)>.json            # 会话文件：messages（可被记忆压缩瘦身）+ updatedAt
└── runs/<enc(sessionId)>/
    └── <enc(runId)>.json            # 单条 run 记录（完整 PersistedRun 快照）
```

```python
# 保存（patch 合并；每次只重写本 run 自己的文件，历史 run 与会话记忆零读改写）
await store.save({
    "sessionId": "u1",
    "runs": {"run-abc": {"runId": "run-abc", "status": "completed", "output": "..."}},
})

# 加载
session = await store.load("u1")
# {"sessionId": "u1", "updatedAt": "...", "messages": [...], "runs": {"run-abc": {...}}}

all_sessions = await store.list()          # [{"sessionId": "u1", "updatedAt": "..."}]
await store.delete_run("u1", "run-abc")    # 删除某次 run
await store.delete("u1")                   # 删除整个 session
```

写入为**原子写**（同目录临时文件 + `os.replace`），进程崩溃不会留下半截 JSON；旧版
单文件格式自动迁移（幂等）。

## 保留策略（RunRetentionPolicy 端口）

run 记录缺省**永不裁剪**（全量可回放）。需要控制磁盘占用时配置 retention：

```python
from se_agent import JsonFileStore, keep_last_runs

# 内置参考实现：保留最近 N 条终态 run（paused 默认永不删，避免挂起恢复失效）
store = JsonFileStore("/tmp/se-store", {"retention": keep_last_runs(20)})

# 其他策略（时间窗、归档后删除、按 agent/status 过滤）实现 RunRetentionPolicy 端口：
class MyRetentionPolicy:
    def select_drops(self, runs, session_id):
        return [r["runId"] for r in runs if r["status"] == "completed" and _expired(r)]

store = JsonFileStore("/tmp/se-store", {"retention": MyRetentionPolicy()})
```

## Runner 自动持久化

```python
from se_agent import SEAgent, AgentConfig, JsonFileStore

agent = SEAgent(AgentConfig(
    ...,
    store=JsonFileStore("/tmp/se-store"),   # 配置即生效，无需自写中间件
))
```

每执行一步 persist 一次，记录：`runId/status/step/messages/data/input/output/error/
agentName/parentRunId/depth/updatedAt/init/resumedFrom`。持久化失败**不阻断 run**：
发 `persistence_warning` 类型化事件 + `AgentRunResult.warnings` 同步透出：

```python
from se_agent import PersistenceWarningEvent

run = agent.run("...")
async for ev in run:
    if isinstance(ev, PersistenceWarningEvent):
        print("持久化失败：", ev.error)
result = await run
for w in result.warnings or []:
    print(w["kind"], w["message"])
```

## 记忆持久化（MemoryMiddleware store 背书）

```python
from se_agent import MemoryMiddleware, JsonFileStore, SEAgent, AgentConfig

store = JsonFileStore("/tmp/se-store")
agent = SEAgent(AgentConfig(
    ...,
    store=store,
    middleware=[MemoryMiddleware({"store": store})],
))

# 进程重启后：load 以落盘历史为准，对话照常续上
```

## 持久化挂起 + 跨进程恢复（resume_run）

工具挂起（B 路线）：`ctx.suspend(payload, {"persist": True})` 记录挂起批次，run 收于
`paused`。恢复时**不需要重新找 run**——`agent.resume_run(session_id, resume_data)`：

```python
run = agent.resume_run("u1", {"call-abc": {"approved": True}})
result = await run
# 恢复重放：挂起点的 ctx.suspend 直接返回恢复数据；先写新 run 记录，成功后消费旧挂起记录
```

- 快照来源：优先 Agent 实例内存；miss 且配置了 store 时从 store 加载该会话最新的 paused
  记录——**进程重启后用同一 store 新建 Agent 即可跨进程恢复**
- `RunOptions.context` 不随会话持久化，跨进程恢复时需重传：`resume_run(..., opts={"context": ...})`

## 自定义 Store

实现协议即可（patch 键 camelCase）：

```python
class PostgresSessionStore:
    def __init__(self, conn):
        self.conn = conn

    async def save(self, patch):
        sid = patch["sessionId"]
        # messages：整体替换；runs：按 runId 合并
        ...

    async def load(self, session_id): ...
    async def list(self): ...
    async def delete_run(self, session_id, run_id): ...
    async def delete(self, session_id): ...
```

## 完整示例：可恢复的对话服务

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, MemoryMiddleware, JsonFileStore


class ChatService:
    def __init__(self, model):
        self.store = JsonFileStore("/var/lib/se/store")
        self.memory = MemoryMiddleware({"store": self.store})
        self.agent = SEAgent(AgentConfig(
            name="chat",
            system_prompt="...",
            model=model,
            store=self.store,
            middleware=[self.memory],
        ))

    async def chat(self, user_id: str, message: str) -> str:
        run = self.agent.run(message, RunOptions(session_id=user_id))
        result = await run
        return result.output

    async def reset(self, user_id: str):
        await self.memory.clear(user_id)   # 内存桶 + store 落盘一并清空


async def main():
    svc = ChatService(model)
    print(await svc.chat("u1", "我叫张三"))
    print(await svc.chat("u1", "我叫什么"))    # 进程重启后仍能记住


asyncio.run(main())
```

下一篇：[13 · 可观测性](./13-observability.md)
