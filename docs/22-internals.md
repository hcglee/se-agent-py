# 22 · se-agent-py 技术内幕 —— 源码讲解

> 面向读者的源码导览：从一次 `agent.run()` 出发，拆解事件系统、RunEngine 状态机、
> 中间件洋葱链、工具执行器、协议层与持久化的设计取舍。对照 TS 版（hcglee/se-agent）逐一对齐，
> Python 版的实现选择（裸 dict + Protocol + pydantic 边界）也会一并解释。

## 0. 全景：五个层次

```
┌─────────────────────────────────────────────────────────────────┐
│ 组合层   team/org/superagent/a2a/mcp        （多 Agent 互操作）  │
├─────────────────────────────────────────────────────────────────┤
│ 扩展层   middleware/*  tools/*              （一切皆中间件）      │
├─────────────────────────────────────────────────────────────────┤
│ 运行时   runtime/agent.py  runtime/runner.py （装配 + 状态机）   │
│         runtime/tool_executor.py  strategies/                   │
├─────────────────────────────────────────────────────────────────┤
│ 内核     core/types/*  core/errors.py       （契约，零依赖逻辑） │
├─────────────────────────────────────────────────────────────────┤
│ 协议     protocol/chat_provider.py          （httpx + SSE）      │
│ 持久化   persistence/json_file_store.py     （每 run 一文件）    │
│ 观测     observability/*                    （Logger/Bus/Trace）│
└─────────────────────────────────────────────────────────────────┘
```

设计铁律（源自 TS 版哲学）：
1. **内核不知道任何扩展**——`core/` 只定义契约（Protocol/Pydantic 模型），不 import 任何 middleware/tools
2. **一切皆中间件**——记忆、技能、后台任务、待办、知识库、护栏、压缩、重试都是 `AgentMiddleware`，构造后放进 `config.middleware` 显式挂载；AgentConfig 没有配置糖
3. **事件是唯一出口**——运行中的一切行为都变成 `SEEvent` 流，`AgentRun` 只是被动视图
4. **流式止步于 rawCall**——策略和主循环只见累积完整的 `LLMResponse`，只有协议层逐 delta 发事件

## 1. 事件系统：23 类事件的实现

[core/types/events.py](file:///workspace/se_agent/core/types/events.py) 用"pydantic 基座 + 普通类子类"双层结构：

```python
class SEEventBase(BaseModel):
    ts: float; run_id: str; parent_run_id: Optional[str]
    agent_name: str; session_id: str

class SEEvent:
    def __init__(self, base, type_name):
        self.ts, self.run_id, ... = base.ts, base.run_id, ...
        self.type = type_name          # 字符串：日志/序列化/EventBus 字符串订阅用
        self.seq: Optional[int] = None # Runner 在 emit 边界填充，run 内从 1 单调递增

class TextDeltaEvent(SEEvent):
    type = "llm_text_delta"
    def __init__(self, base, seed): super().__init__(base, "llm_text_delta"); self.delta = seed["delta"]
```

**为什么不用 pydantic 全家桶？** 业务字段（delta、message、tool_calls）类型各异且消费侧
高频访问，普通类属性访问零开销；基座字段用 pydantic 保证跨序列化稳定。`to_event(base, seed)`
工厂按 `type` 字符串分发到子类——它是唯一"字符串 → 类"的映射点（磁盘重放、测试构造共用）。

**消费侧铁律**：业务分支一律 `isinstance(ev, TextDeltaEvent)`；`ev.type` 只用于日志展示、
`EventBus` 字符串订阅和 TraceRecorder 序列化。

`seq` 与断点重放：Runner 每 emit 一个事件就分配 `seq`；`run.from_seq(n)` 重置消费游标，
从溢出磁盘日志 → 内存窗口 → 实时流三级回放（见 §3.4）。跨序列化后字段名是 camelCase
（`runId`/`agentName`），由 `_event_to_dict` 的 snake→camel 转换统一处理，`_revive_event`
负责把 JSON 行还原成真正的类实例（`message`/`call` 字段重新 `model_validate`）。

## 2. 错误体系：结构化到事件

[core/errors.py](file:///workspace/se_agent/core/errors.py) 定义五个错误类与一个摘要函数：

- `SEError`：框架通用错误基类；`ProtocolError(status, body)`：协议层 HTTP 错误，携带状态码与响应体
- `CancelledError` / `MaxStepsError` / `PauseSignal`（B 路线挂起的控制流信号）
- `to_error_summary(e)`：把异常压成可 JSON 序列化的 `{name, message, status?, retryable?, body?}`——
  按 429/5xx 启发 `retryable`；`run_failed` 事件携带它，UI 按字段分类提示（检查密钥/稍后重试），
  不用正则解析 message 文本

## 3. RunEngine：单次 run 的状态机（runner.py）

[runtime/runner.py](file:///workspace/se_agent/runtime/runner.py) 是全框架最核心的文件。
`SEAgent.run()` 只做装配；真正的工作都在 `RunEngine`。

### 3.1 构造：解析恢复信息 + 组装洋葱链

```python
resume = init.get("resume")
direct = resume if (resume and "state" in resume) else None   # 直接快照形态
self.state = direct["state"] if direct else AgentState(status="running", messages=[], step=0, data={})
```

- **A/B 两种恢复形态**：`{"state":..., "pending":..., "resumeData":...}`（内存快照，构造时确定）
  或 `{"load": <async fn>, "resumeData":...}`（store 路线，boot 时异步加载）
- 中间件被 `rebucket()` 分成三组钩子列表：`llm_middlewares` / `acting_middlewares` / `run_middlewares`
  （鸭子探测 `getattr(m, "on_llm_call", None)`——中间件按需实现钩子）
- `RunOptions.schema` 是糖：`attach_structured_middleware()` 把 `StructuredOutputMiddleware(schema)`
  追加进链尾并注册其虚拟工具

### 3.2 主循环 execute()

```python
while True:
    for content in self._injector.drain():      # ① 插话：每步构建请求前 drain
        self.state.messages.append(ChatMessage(role="user", ...))
        self.emit({"type": "message_injected", ...})
    if self.controller.signal.cancelled: raise CancelledError(...)
    if self.controller.interrupt_reason:        # ② 优雅中断：步骤边界挂起
        return await self.pause_result()
    if self.state.step >= max_steps:            # ③ 达上限：fail 或 force_answer
        ...req.tools = None                     #    force_answer 剥掉工具，结构化中间件会重挂
    self.emit({"type": "step_started", "step": self.state.step})
    request = self.apply_run_overrides(await strategy.build_request(self.sctx))
    response = await self.call_llm(request, self.state.step)   # ④ 洋葱链 → raw_call
    self.state.messages.append(response.message)
    # ⑤ 终止型工具协议：registry 中 terminates=True 的工具被调用即终止（结构化输出靠它）
    if terminate_call: return await self.finish_result(...)
    acting = await self._execute_acting(tcs, self.ctx, self.state)   # ⑥ 工具洋葱链
    if acting.pending_calls: return await self.pause_persist(...)    #    B 路线挂起
    decision = await strategy.after_step(self.sctx, StepOutcome(...))
    await self.persist()
    if decision.get("done"): return await self.finish_result(decision["output"])
```

要点：
- **inject 在构建请求前 drain**——模型本轮立即可见，不需要打断当前步
- **interrupt 检查在步骤边界**——当前步完整跑完，状态一致后 paused
- **消息只在完整响应后入栈**——流式中断不会留下半截 assistant 消息
- **收尾增量**：`finally` 里 `increment = state.messages[start_index:]`（开头 system 滤除），
  经 `RunScope.messages` 交给记忆中间件落账——这是"记忆进请求层而非状态层"的配套

### 3.3 中间件洋葱链：三个 dispatch 闭包

```python
async def dispatch(i, patch=None):
    if patch and patch.get("request") is not None:
        scope.request = patch["request"]
    if i >= len(self.llm_middlewares):
        scope.response = await self.raw_call(scope.request, step); return
    await self.llm_middlewares[i](scope, lambda p=None: dispatch(i + 1, p))
```

三个阶段同构：`RunScope`（`next({"result": ...})` 可 patch 终值——结构化中间件用它回填
`structured_output`）、`LLMCallScope`（可改写 request / 替换 response 短路，护栏拒绝就是这么做的）、
`ActingScope`（可改写 calls 批次）。

### 3.4 事件队列：缓冲上限 + 溢出落盘 + 游标重放

`emit()` 的完整路径：

```
seed → to_event → 分配 seq → EventBus 分发（若配置）
     → 缓冲满？溢出目录存在则把最旧事件追加进 NDJSON，否则丢最旧 text_delta（warn 一次）
     → append 入窗 → 唤醒一个 waiter
```

`iter_events()` 是游标驱动的三级回退：

```python
while True:
    if self._spill_path and cursor <= spilled_count:   # ① 磁盘日志
        yield await self._read_spilled(cursor)
    elif 第一个 seq >= cursor 的缓冲事件存在:           # ② 内存窗口（顺带补写溢出日志）
        yield 该事件; cursor += 1
    elif self._closed and cursor > seq_counter: return # ③ 流结束
    else: await waiter                                  # ④ 追平实时边缘，等待唤醒
```

溢出写是**任务链**（每个写任务先等前一个完成）保证追加顺序；`_close_queue()` 在 run 终态时
把窗口残余全部刷盘，保证磁盘日志覆盖到 `seq_counter`——之后 `from_seq(n)` 全程可重放。

### 3.5 任意点挂起 ctx.suspend()：A/B 双路线

```python
async def handle_suspend(self, opts=None):
    if persist and self.resume_data and suspend_id in self.resume_data:
        return self.resume_data[suspend_id]          # B 路线恢复重放：直接返回恢复数据
    self.emit({"type": "external_input_required", ...})
    if persist: raise PauseSignal(suspend_id)        # B 路线：run 收于 paused
    fut = asyncio.Future(); self._suspend_waiters[suspend_id] = {...}   # A 路线：进程内等待
    return await _wait_or_cancel(fut, signal)        # 带 abort 感知 + 超时兜底
```

工具场景挂起点 ID 默认 `call_id`；恢复重放时"工具从头重跑、挂起点直接返回恢复数据"
（LangGraph interrupt 语义：挂起前副作用需幂等）。

### 3.6 终态收尾与持久化

四个终态构造器共享同一骨架：改 `state.status` → 构造 `AgentRunResult` → `await self.persist()`
→ emit 终态事件。`fail_or_cancel(e)` 额外提取 `partial_output`（最后一条 assistant 文本）并把
`run_failed` 的 error 换成 `to_error_summary`。`persist()` 每步调用一次；失败**不阻断 run**，
走三重可观测出口：`logger.warn` + `persistence_warning` 事件 + `warnings.append`（随
`AgentRunResult.warnings` 透出）。恢复路线首次落盘成功后 `delete_run` 消费旧挂起记录
（先写新后删旧，崩溃窗口内旧记录仍在）。

### 3.7 abort 的取消语义

`_AgentRun.abort()` = `controller.abort(reason)` + `future.cancel()`。任务内 `except
asyncio.CancelledError → fail_or_cancel` 把取消转成 `cancelled` 终态结果（不是裸抛）；任务
在首步前被 cancel 的边界情况由 `__await__` 的 `_wait()` 兜底转换——保证 `await run` 永远
拿到 `AgentRunResult` 而不是异常穿透。

## 4. SEAgent：装配器（runtime/agent.py）

构造期五件事：

1. **工具注册**：`config.tools` + 各中间件自带 `tools`（如 SkillMiddleware 的 load_skill）
   统一进 `ToolRegistryImpl`
2. **后台能力发现**：`isinstance(m, BackgroundTaskMiddleware)` 找出实例，把 `manager`/`threshold_ms`
   接线进 `_deps`——未挂载则后台能力关闭（工具的 `background` 声明被无视）
3. **策略解析**：None → ReActStrategy；callable → 工厂；其余原样
4. **挂起快照回调**：`onPauseSnapshot` 把 paused 快照按 sessionId 存进 `_suspended_runs`
5. **事件溢出目录解析**：`"default"` → 系统临时目录；None 关闭

`run()` 的同会话串行排队：`serialize_same_session=True` 时，`startGate` 指向本会话上一个
engine 的 `promise`（Task），新 run 的 `_run_task` 先 `await gate`（吞异常）再 boot；
排队尾指针 `_gate_after` 指向**完整收尾**（含中间件洋葱）的 promise。

`resume_run(session_id, resume_data)`：内存快照 miss 且配置了 store 时，用
`load_suspended_from_store()` 取该会话最新的 paused 记录重建快照（init 子集回填
schema/providerOptions/... 派生字段）——**进程重启后用同一 store 新建 Agent 即可跨进程恢复**。

## 5. 工具系统

### 5.1 定义三形态

- [create_tool.py](file:///workspace/se_agent/tools/create_tool.py)：手写 schema 的工厂，产出"属性 + execute"的对象
- [decorator.py](file:///workspace/se_agent/tools/decorator.py)：`@tool` 从函数签名/docstring 自动派生 schema
  （`_build_from_signature`；Pydantic 模型参数直接 `model_json_schema`）；`@tool({...})` 方法标注模式 +
  `collect_tools(instance)` 批量收集（schema 缺省仍从签名派生——单一事实源）
- 权限与工具**定义在一起**：`tool.permission` 字段，权限函数只服务本工具；`call.args`
  已解析（`ToolCall.args` property，非法 JSON 返回 `{}`），无需 name 字符串匹配

### 5.2 ToolExecutor：串行 / 并行分段 / 后台竞速

[runtime/tool_executor.py](file:///workspace/se_agent/runtime/tool_executor.py)：

- **入口规范化**：`_normalize_calls` 把 dict 调用统一成 `ToolCall`（raw_call 产出 dict），
  之后权限/事件/modify 全程属性访问
- **并行分段**：默认并行；遇到 `parallel=False` 的工具把批次切开——它前面的段并行 gather，
  它自己串行执行，后面的段继续并行
- **单次执行**：`_check_permission`（approve/modify/deny）→ `tool_call_started` → 后台竞速分流 →
  `_exec_body`（str/dict/async-generator 三种返回形态；generator 逐块 `tool_result_delta`）→
  `tool_call_completed`
- **后台竞速**：`asyncio.wait_for(exec, threshold_ms)` 超时则转 `BackgroundTaskManager`，
  立即返回占位 `taskId=bg-xxx`；配套 `task_status`/`task_wait` 工具由 task_tools.py 提供

### 5.3 注册表

`ToolRegistryImpl.register/get/has/list` + `get_tool_schemas()`（LLM 请求的 tools 数组）。
`register_tool(tool, bg_enabled)` 在挂载了后台中间件时自动补注 task 工具。

## 6. 协议层：零 SDK 的 OpenAI 兼容客户端

[protocol/chat_provider.py](file:///workspace/se_agent/protocol/chat_provider.py)：
`ChatCompletionsProvider` 用 httpx 手写 `POST {base_url}/chat/completions`：

- `stream()`：SSE 逐行解析 `data:`，映射 6 种协议事件（`text_delta`/`reasoning_delta`/
  `tool_call_delta`（按 index 累积 args）/`content_part`/`finish`（含 usage）/`error`）；
  `request_usage` 控制 `stream_options.include_usage`
- `complete()`：非流式降级（`supports_stream=False` 或 RunOptions.stream=False）
- `runner.raw_call()` 聚合协议流为 `LLMResponse`：text 拼接、tool_calls 按 id 排序、
  content 多模态部件合并——**策略/主循环永远只见完整响应**
- `create_siliconflow_model()`：只从环境变量读（`SILICONFLOW_API_KEY`/`SILICONFLOW_MODEL`，
  回退 `SE_*`），缺 Key/模型名早失败抛 `ProtocolError`，**绝不内置模拟回退或硬编码模型 ID**

`Model` 抽象基类（`complete` + `stream` async generator + `supports_stream` 属性）是自定义
模型的接入点；`ModelOptions` 是它的配置。

## 7. 一切皆中间件：内置九件套

| 中间件 | 挂载产物 | 核心机制 |
|---|---|---|
| `MemoryMiddleware` | — | load（store 背书/压缩/跳过 resumed）→ inject_after_system → append（失败告警不阻断）|
| `SkillMiddleware` | load_skill 工具 | 索引每 run 注入 system 一次（once_per_run） |
| `BackgroundTaskMiddleware` | task_status/task_wait | Agent 装配期 isinstance 发现；BACKGROUND_TASK_GUIDE 注入 |
| `TodoMiddleware` | todo_write/todo_list | 清单动态渲染进 system（每步可见） |
| `KnowledgeMiddleware` | knowledge_search | 首次请求 RAG 注入 + 模型主动检索共享同一 store |
| `StructuredOutputMiddleware` | 虚拟工具(terminates) | tool_choice 强制 + `_parsed` 捕获 + on_run patch 结果 |
| `GuardrailMiddleware` | — | input 拒绝 → 短路不发请求；output 命中 → 替换响应 |
| `CompactionMiddleware` | — | 请求视图压缩：轮边界裁剪 + 老工具结果收缩占位 |
| `RetryMiddleware` | — | 仅 429/5xx/网络错误，指数退避，取消不重试 |

### 7.1 MemoryMiddleware 的双层隔离

```python
self._histories: Dict[str, List]   # run_id → 本 run 注入的历史活引用（run 收场即清理）
self._sessions: Dict[str, List]    # session_id → 会话桶（跨 run 持续）
```

- `on_run` 前段：store 背书时**以落盘历史为准**（跨进程可靠恢复）；超 `maxMessages` 先压缩
  （压缩器返回原数组 = 无可压缩，不发声不落盘），然后 `_histories[run_id] = bucket`（活引用，
  压缩对同 run 后续调用可见）
- `on_llm_call`：`inject_after_system(request, history)`——state 只含本次 run，历史逐步垫进请求
- `on_run` 后段：`scope.messages`（内核增量）并入会话桶 + store 落盘；失败推
  `scope.warnings` + 发 `memory_warning` + logger.warn——**三重可观测，run 不失败**
- 压缩走 `MemoryCompressor` 端口（[memory/compressors.py](file:///workspace/se_agent/memory/compressors.py)
  的 Truncate/Summarize 是参考实现）：返回**新列表** = 已压缩（发 `memory_compacted`），
  返回原数组 = no-op；tool 配对不拆散由压缩器的 `_cut_index` 保证

### 7.2 CompactionMiddleware 的两个机制

1. **轮边界裁剪**：只在 user 消息处切割（tool 消息必然与发起它的 assistant(toolCalls) 同轮，
   user 边界整轮同弃绝不拆配对）；可选 summarize 生成 `[历史摘要]` 替代
2. **老工具结果收缩**：裁剪后仍超预算时，把 keepRecent 窗外的 tool 消息内容替换为
   `[工具结果已压缩（原 N 字符）]` 占位——消息全保留、只缩内容，配对天然安全

注意它只改 `scope.request.messages`（请求视图），`state.messages` 与持久化不受影响。

## 8. 持久化：每 run 一文件

[persistence/json_file_store.py](file:///workspace/se_agent/persistence/json_file_store.py)：

```
<dir>/<enc(sessionId)>.json           # 会话文件：messages + updatedAt（可被记忆压缩瘦身）
<dir>/runs/<enc(sessionId)>/<enc(runId)>.json   # 单条 run 记录（完整快照）
```

- **为什么分置**：引擎每步 persist 只重写**本 run 自己**的文件——历史 run 与会话记忆零读改写；
  大会话不会随 run 数线性放大写放大
- `_enc()`：encodeURIComponent 等价（sessionId/runId 是任意字符串，防路径注入）
- **原子写**：同目录临时文件 + `os.replace`（进程崩溃不留半截 JSON）；pydantic 模型递转 dict
- **patch 合并语义**：messages 整体替换、runs 按 runId 落独立文件；camelCase patch 键对齐 TS
- **旧格式迁移**：首次 load/save/delete_run 时把"单文件内联 runs"拆为独立文件（幂等）
- **retention**：`RunRetentionPolicy.select_drops(runs, session_id)` 端口——本会话产生终态 run
  落盘时评估；`keep_last_runs(n)`（persistence/retention.py）保留最近 N 条、paused 永不删
  （删了挂起恢复就失效）

## 9. 多 Agent 组合层

- **Team**（[team/team.py](file:///workspace/se_agent/team/team.py)）：轮转/自定义/selector 选人 →
  成员 agent.run(完整会议记录) → 追加 transcript → stopWhen/maxRounds；成员事件经 EventBus
  冒泡，`render_run(run, show_role=True)` 即得"── [角色] ──"流式
- **Org**（team/org.py）：主管输出 `@成员名 任务` 文本 → 解析器抽取出委派 → 子 agent 独立 run →
  汇报回填主管下一轮；`delegations` 记录全程
- **SuperAgent**（superagent/superagent.py）：trigger → policy.gate（确定性过滤，如闲聊）→
  Router（真实模型研判 ignore/任务）→ Worker（真实模型处理）→ `onReply` 回调；
  threads/tickets/evals 状态可观测，`wait_idle()` 等待排空
- **A2A**（[a2a/](file:///workspace/se_agent/a2a/__init__.py)）：暴露侧 `serve_a2a` 用 stdlib
  ThreadingHTTPServer + 独立事件循环线程，JSON-RPC `message/send`（整段）与 `message/stream`
  （SSE：WORKING → artifact → 终态），AgentCard 发现；消费侧 `create_a2a_agent` 用 httpx
  SSE 解析 + `message/send` 降级——一次委派 = 一个 A2A task，零第三方依赖

## 10. 可观测性三件套

- `ConsoleLogger`（AGENT_LOG_LEVEL 环境变量）/ `silentLogger`
- `EventBusImpl`：`on(事件类或字符串, handler)` 双通道——字符串表 + `_class_typed: Dict[type, Set]`
  （emit 时 isinstance 遍历分发）；`on_any` 全量；handler 异常隔离（logger 记录不影响其他 handler）
- `TraceRecorder`：attach(bus) 收全量事件 → `dump(path)` 导出 JSON（recordedAt/count/events）

## 11. Python 版的实现选择（与 TS 的差异点）

| 议题 | TS | Python 版取舍 |
|---|---|---|
| 事件结构 | TS class + 字段 | pydantic 基座 + 普通类子类（属性访问零开销，基座跨序列化稳定）|
| 契约 | interface | `typing.Protocol` + `@runtime_checkable`（鸭子即可，不强求继承）|
| 线上格式 | JSON 对象 | 事件落盘/重放保持 camelCase（`_to_camel`），内存属性 snake_case |
| SSE | fetch + ReadableStream | httpx AsyncClient 逐行解析 |
| A2A | @a2a-js/sdk + express | stdlib ThreadingHTTPServer + httpx（零第三方依赖）|
| 工具 schema | 显式声明 | 函数签名/Pydantic 派生（运行时有类型信息，单一事实源），显式 schema 可覆盖 |
| 后台任务 | Promise 竞速 | `asyncio.wait_for` 竞速 + Task 句柄 |
| 取消 | AbortSignal | controller + `future.cancel()`，`__await__` 兜底保证终态结果 |

## 12. 读源码的推荐路径

1. [core/types/events.py](file:///workspace/se_agent/core/types/events.py) → 事件全景
2. [runtime/runner.py](file:///workspace/se_agent/runtime/runner.py) 的 `execute()` → 主循环
3. `emit/iter_events/_append_to_spill` → 事件队列三级回退
4. [runtime/agent.py](file:///workspace/se_agent/runtime/agent.py) → 装配与 resume_run
5. [runtime/tool_executor.py](file:///workspace/se_agent/runtime/tool_executor.py) → 工具执行
6. [middleware/memory_middleware.py](file:///workspace/se_agent/middleware/memory_middleware.py) → 中间件配方的参考实现
7. [protocol/chat_provider.py](file:///workspace/se_agent/protocol/chat_provider.py) → 协议层
8. [persistence/json_file_store.py](file:///workspace/se_agent/persistence/json_file_store.py) → 持久化
