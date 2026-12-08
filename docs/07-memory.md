# 07 · Memory —— 记忆（一切皆中间件）

> 记忆能力全部以**中间件**形态存在：内置参考实现 `MemoryMiddleware`（对话记忆、会话分
> 桶、store 背书、压缩、`clear`），RAG 语义注入由 `KnowledgeMiddleware` 承担，多记忆 =
> 挂多个记忆中间件，自定义记忆 = 写一个记忆中间件。框架没有独立的记忆组件层——
> 没有 Memory 接口、没有 BufferMemory / VectorMemory / compose_memories。

## 快速上手：MemoryMiddleware

```python
from se_agent import SEAgent, AgentConfig, MemoryMiddleware

memory = MemoryMiddleware()   # 会话分桶 + 压缩（默认 40 条触发、保留最近 4 条）

agent = SEAgent(AgentConfig(
    name="chat",
    system_prompt="你是聊天助手，记住用户告诉你的事。",
    model=model,
    middleware=[memory],      # 显式挂载（AgentConfig 无 memory 糖）
))

run1 = agent.run("我叫张三", RunOptions(session_id="u1"))
await run1

run2 = agent.run("我叫什么？", RunOptions(session_id="u1"))
result = await run2   # 模型应能答出"张三"
```

### store 背书（跨进程）

```python
from se_agent import MemoryMiddleware, JsonFileStore

store = JsonFileStore("/tmp/store")            # 目录式存储（会话文件 + runs/ 每 run 一文件）
memory = MemoryMiddleware({"store": store})

# load：以落盘历史为准（跨进程可靠恢复）
# append：整体落盘
# clear(session_id)：内存桶 + 落盘一并清空
```

### clear —— 重置会话

```python
await memory.clear("u1")   # 退出登录、重置会话：清空内存桶与 store 落盘历史
```

### compression —— 历史压缩

会话历史超过 `maxMessages` 触发压缩（`tool_call`/`tool_result` 配对不拆散），每次压缩发
`memory_compacted` 事件（UI 可据此提示"较早对话已压缩"）：

```python
from se_agent import MemoryMiddleware, TruncateCompressor, SummarizeCompressor

# 1) 截断（默认）：保留最近 keepRecent 条原文
memory = MemoryMiddleware({"compression": {"maxMessages": 40, "keepRecent": 4}})

# 2) 摘要：被压缩旧消息经 model 生成摘要注入历史开头；摘要失败自动降级截断
memory = MemoryMiddleware({
    "compression": {"maxMessages": 40, "keepRecent": 4, "model": summary_model},
})

# 3) 显式压缩器（MemoryCompressor 端口，应用整体替换）
memory = MemoryMiddleware({
    "compression": {"maxMessages": 40, "compressor": TruncateCompressor(keep_recent=8)},
})

# 4) 关闭压缩
memory = MemoryMiddleware({"compression": {"strategy": "none"}})
```

内置参考实现：

| 压缩器 | 行为 |
|---|---|
| `TruncateCompressor(keep_recent)` | 直接截断，保留最近 N 条；切割点落在 tool 结果上时左移保持配对 |
| `SummarizeCompressor(model, keep_recent)` | 旧消息经 model 产出摘要（保留用户事实/决定/未完成事项），失败降级截断 |

## 事件与告警

| 事件 | 时机 | 语义 |
|---|---|---|
| `memory_compacted` | 每次压缩后 | `before/after/removed/summarized` 字段 |
| `memory_warning` | append 落账失败 | run 不失败（本轮对话未进历史），`scope.warnings` 同步透出 |

```python
from se_agent import MemoryCompactedEvent, MemoryWarningEvent

bus.on(MemoryCompactedEvent, lambda e: print(f"压缩 {e.before}→{e.after}"))
run = agent.run("...")
result = await run
for w in result.warnings or []:
    print(w["kind"], w["message"])
```

## RAG：KnowledgeMiddleware（替代 VectorMemory）

语义注入不再是记忆组件——知识库就是一个中间件，文档经 `hash_embedding` 离线确定性向
量化（零外部服务；换向量库 = 换 `store`/`embed` 参数）：

```python
from se_agent import KnowledgeMiddleware

kb = KnowledgeMiddleware({
    "documents": [
        "公司年假政策：入职满一年 10 天……",
        "报销流程：发票提交到财务系统……",
    ],
    "topK": 2,
    "minScore": 0.1,
})

agent = SEAgent(AgentConfig(..., middleware=[kb]))
# 1) 自动注入：每次 run 首次请求按用户输入检索 top-k 追加进 system
# 2) 主动检索：kb 自带 knowledge_search 工具（模型按需多轮检索）
```

向量原语（`InMemoryVectorStore` / `hash_embedding` / `cosine_similarity`）保留，
`KnowledgeMiddleware` 与 `create_knowledge_search_tool` 共享同一 store 即共享同一知识库。

## 多记忆 = 多中间件

```python
agent = SEAgent(AgentConfig(
    name="chat",
    model=model,
    middleware=[
        MemoryMiddleware(),                    # 对话记忆
        KnowledgeMiddleware({"documents": docs}),  # 知识库注入
        CompactionMiddleware({"maxInputTokens": 24000}),  # 循环内压缩（排在更内层）
    ],
))
```

## 自定义记忆 = 写一个记忆中间件

`MemoryMiddleware` 本身就是该配方的内置参考实现——复制改造即可：

```python
class RedisMemoryMiddleware:
    name = "memory"

    def __init__(self, redis):
        self.redis = redis

    async def on_run(self, scope, next):
        run = scope.run
        if not run.resumed:
            raw = await self.redis.lrange(f"hist:{run.session_id}", 0, -1)
            history = [ChatMessage(**json.loads(r)) for r in raw]
            scope.run._history = history
        try:
            await next()
            for m in scope.messages or []:
                await self.redis.rpush(f"hist:{run.session_id}", json.dumps(m.model_dump()))
        except Exception as e:
            scope.warnings.append({"kind": "memory", "message": "append 失败", "error": str(e)})
            run.emit({"type": "memory_warning", "phase": "append", "error": str(e)})


    async def on_llm_call(self, scope, next):
        if getattr(scope.run, "_history", None):
            inject_after_system(scope.request, scope.run._history)
        await next()

agent = SEAgent(AgentConfig(..., middleware=[RedisMemoryMiddleware(redis)]))
```

## 内部机制（MemoryMiddleware 契约）

| 阶段 | 行为 |
|---|---|
| `on_run` 前段（load） | 取本会话历史（store 背书时以落盘为准）；超限先压缩再注入；恢复重放 run（`ctx.resumed`）跳过 |
| `on_llm_call` | 每次调用都把历史垫在本次消息之前（`inject_after_system`）；state 只含本次 run，注入逐步进行 |
| `on_run` 后段（append） | `scope.messages`（内核填充的本次增量）并入会话桶；store 背书时整体落盘；失败只告警不阻断 |
| 压缩 | `MemoryCompressor` 端口；`memory_compacted` 事件 |

下一篇：[08 · Middleware —— 中间件](./08-middleware.md)
