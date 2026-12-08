# 08 · Middleware —— 中间件

> 中间件是 se-agent 的扩展点：在 run、LLM 调用、工具执行三个阶段插入自定义逻辑。

## 三阶段模型

```
┌──────────────────────────────────────────────┐
│  RunScope (整个 run 一次)                     │
│   ┌────────────────────────────────────────┐ │
│   │  Loop                                  │ │
│   │   ┌──────────────────────────────────┐ │ │
│   │   │ LLMCallScope (每次模型调用)      │ │ │
│   │   └──────────────────────────────────┘ │ │
│   │   ┌──────────────────────────────────┐ │ │
│   │   │ ActingScope (每次工具批量执行)   │ │ │
│   │   └──────────────────────────────────┘ │ │
│   └────────────────────────────────────────┘ │
└──────────────────────────────────────────────┘
```

| 阶段 | 钩子 | 触发频率 |
|---|---|---|
| Run | `on_run` | run 一次 |
| LLM 调用 | `on_llm_call` | 每次模型调用（含重试） |
| 工具执行 | `on_acting` | 每次工具批量执行 |

## 最小中间件

```python
class LoggingMiddleware:
    name = "logging"
    tools = None  # 中间件也可以贡献工具

    async def on_llm_call(self, scope, next):
        print(f"LLM 调用: {scope.request.messages[-1].content[:50]}")
        await next()
        print(f"LLM 响应: {scope.response.message.content[:50] if scope.response else 'None'}")


agent = SEAgent(AgentConfig(..., middleware=[LoggingMiddleware()]))
```

## Scope 详解

### RunScope

```python
scope.run        # RunContext
scope.input      # 用户输入
scope.result     # AgentRunResult（on_run 末尾可改写，支持 next({"result": ...}) patch）
scope.messages   # 本次 run 新增的消息增量（开头 system 滤除；on_run 末尾由内核填充）
scope.warnings   # 非致命告警收集（list，内核创建；随 AgentRunResult.warnings 透出）
scope.error      # 异常
```

### LLMCallScope

```python
scope.run        # RunContext
scope.request    # LLMRequest（可改写：加 system / 改 tools / 改温度）
scope.response   # LLMResponse（next() 之后有值）
scope.error      # 异常
```

### ActingScope

```python
scope.run        # RunContext
scope.step       # 当前步
scope.calls      # list[ToolCall]（可改写：增删改工具调用）
scope.results    # list[ToolResult]（next() 之后）
scope.error      # 异常
```

## next() 与短路

`await next()` 继续执行后续中间件 + 真实操作。**不调用 next() 就是短路**：

```python
class CacheMiddleware:
    def __init__(self):
        self.cache = {}

    async def on_llm_call(self, scope, next):
        key = str(scope.request.messages)
        if key in self.cache:
            scope.response = self.cache[key]
            return  # 短路，不调 next()，不发请求
        await next()
        self.cache[key] = scope.response
```

## 改写请求

```python
class PromptInjector:
    async def on_llm_call(self, scope, next):
        from se_agent import append_to_system
        append_to_system(scope.request, "\n\n请用中文回答")
        await next()
```

## 工具贡献

中间件可以携带 `tools`，构造时自动注册：

```python
class TimerMiddleware:
    tools = [
        # 一个 get_current_time 工具
    ]

    async def on_llm_call(self, scope, next):
        await next()
```

## 内置中间件（一切皆中间件：统一类构造、显式挂载）

内置扩展统一 `XxxMiddleware(...)` 构造后放进 `config.middleware`，**没有工厂函数、
没有 AgentConfig 配置糖**：

| 中间件 | 用途 |
|---|---|
| `MemoryMiddleware(options)` | 对话记忆（见 07） |
| `SkillMiddleware(skills)` | 技能提示 + load_skill 工具（见 09） |
| `BackgroundTaskMiddleware(threshold_ms)` | task_status / task_wait 工具 + 后台任务管理器 |
| `TodoMiddleware()` | 待办清单（todo_write / todo_list 工具 + system 注入） |
| `KnowledgeMiddleware(options)` | 知识库 RAG 注入 + knowledge_search 工具（见 07） |
| `StructuredOutputMiddleware(schema)` | 结构化输出（见 11） |
| `GuardrailMiddleware(options)` | 输入/输出审查 |
| `CompactionMiddleware(options)` | 循环内上下文压缩（见 07） |
| `RetryMiddleware(opts)` | 内置重试（指数退避，仅网络类错误/429/5xx；取消错误不重试） |

```python
from se_agent import TodoMiddleware, CompactionMiddleware, RetryMiddleware

agent = SEAgent(AgentConfig(
    ...,
    middleware=[
        TodoMiddleware(),                            # 清单驱动多步任务
        CompactionMiddleware({"maxInputTokens": 24000}),  # 超预算时压缩请求视图
        RetryMiddleware({"maxRetries": 2}),          # 429/5xx 自动重试
    ],
))
```

## 组合多个中间件

中间件按列表顺序组成链：

```python
agent = SEAgent(AgentConfig(
    ...,
    middleware=[
        LoggingMiddleware(),        # 1. 最先 on_llm_call 进入
        GuardrailMiddleware(...),   # 2. 之后
        MemoryMiddleware(),         # 3. 最后
    ],
))
```

执行顺序（洋葱模型）：
```
Logging.on_llm_call 进入
  Guardrail.on_llm_call 进入
    Memory.on_llm_call 进入
      真实 LLM 调用
    Memory.on_llm_call 退出
  Guardrail.on_llm_call 退出
Logging.on_llm_call 退出
```

## 完整示例：审计中间件

```python
class AuditMiddleware:
    def __init__(self, audit_log):
        self.log = audit_log

    async def on_run(self, scope, next):
        self.log.append({"event": "run_start", "run_id": scope.run.run_id, "user": scope.run.user_id})
        await next()
        self.log.append({
            "event": "run_end",
            "run_id": scope.run.run_id,
            "status": scope.result.status,
            "steps": scope.result.steps,
            "usage": scope.result.usage,
        })

    async def on_acting(self, scope, next):
        for call in scope.calls:
            self.log.append({"event": "tool_call", "run_id": scope.run.run_id, "tool": call.name, "args": call.arguments})
        await next()
```

## 工具函数：inject.py

se-agent 提供 3 个注入助手：

```python
from se_agent import append_to_system, inject_after_system, once_per_run

# 追加到 system 消息末尾（无 system 自动创建）
append_to_system(request, "\n\n额外指令")

# 在 system 之后、其他消息之前插入历史
inject_after_system(request, history_messages)

# 同一 run 内只触发一次的守卫
last = {"run_id": None}
if once_per_run(scope.run.run_id, last):
    # 本 run 第一次
    ...
```

下一篇：[09 · Skills](./09-skills.md)
