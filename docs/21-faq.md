# 21 · FAQ 与最佳实践

> 常见疑问、踩坑、最佳实践速查。

## FAQ

### Q1：se-agent 和 LangChain / AutoGen 的区别？

| 维度 | se-agent | LangChain | AutoGen |
|---|---|---|---|
| 学习曲线 | 极简，3 个核心概念 | 陡峭（Chain/Agent/Tool/Memory...） | 中等 |
| 依赖 | pydantic + httpx | 大量 | 中等 |
| 可控性 | 事件驱动，主循环透明 | 黑盒较多 | 中等 |
| 多 Agent | Team / Org / SuperAgent | 通过组合 | 原生 |
| 适用 | 需要精确控制 Agent 行为 | 快速原型 | 多 Agent 研究 |

### Q2：支持哪些 LLM？

任何**兼容 OpenAI Chat Completions 协议**的端点：
- OpenAI（gpt-4o / gpt-4o-mini / o1 / ...）
- DeepSeek
- 阿里通义（兼容模式）
- 月之暗面 Kimi
- 智谱 GLM
- 私有部署（vLLM / Ollama / FastChat）
- 任何 HTTP 网关

非 OpenAI 兼容的（如 Anthropic 原生协议）：自己实现 `Model` 协议，或在前面架一个协议转换代理（如 LiteLLM）。

### Q3：流式和非流式怎么选？

```python
# 流式（默认）：增量输出，UX 好
agent = SEAgent(AgentConfig(..., stream=True))

# 非流式：整段返回，协议简单
agent = SEAgent(AgentConfig(..., stream=False))
```

或 run 级覆盖：

```python
agent.run("...", RunOptions(stream=False))
```

### Q4：怎么处理上下文窗口超限？

两层方案：会话级用 MemoryMiddleware 压缩（记忆进请求层），单次请求级用
CompactionMiddleware（压缩请求视图，state 与持久化不受影响）：

```python
from se_agent import MemoryMiddleware, CompactionMiddleware

agent = SEAgent(AgentConfig(
    ...,
    middleware=[
        MemoryMiddleware({"compression": {
            "maxMessages": 40,
            "keepRecent": 4,
            "model": cheap_model,  # 用便宜模型做摘要（可选）
        }}),
        CompactionMiddleware({"maxInputTokens": 24000}),
    ],
))
```

### Q5：怎么限制 token 用量？

单步限制：

```python
agent.run("...", RunOptions(max_tokens=2048))
```

总额监控：用 EventBus 统计

```python
from se_agent import RunCompletedEvent

total = 0
def on_completed(ev):
    global total
    if ev.usage:
        total += ev.usage.total_tokens
        if total > 100_000:
            alert("用量超阈值")

bus.on(RunCompletedEvent, on_completed)
```

### Q6：如何运行真实模型集成测试？

项目示例和模型集成测试直接调用硅基流动，不使用模拟模型。通过环境变量提供凭据与模型 ID：

```bash
export SILICONFLOW_API_KEY="你的 API Key"
export SILICONFLOW_MODEL="本次使用的模型 ID"
export PYTHONPATH=/workspace

python3 -m pytest tests/ -q
python3 docs/examples/00_hello.py
```

真实 API 测试会产生调用费用，输出也可能随模型和温度变化。测试断言关注运行状态、事件类型、工具参数、结构化字段和记忆效果，不要求固定措辞。请不要把 API Key 写入源码、测试数据或报告。

### Q7：怎么实现重试？

写中间件：

```python
class RetryMiddleware:
    def __init__(self, max_retries=3):
        self.max_retries = max_retries

    async def on_llm_call(self, scope, next):
        for attempt in range(self.max_retries):
            try:
                await next()
                return
            except ProtocolError as e:
                if e.status and 400 <= e.status < 500 and e.status != 429:
                    raise  # 4xx 不重试（429 除外）
                if attempt == self.max_retries - 1:
                    raise
                await asyncio.sleep(2 ** attempt)
```

### Q8：怎么做缓存？

LLMCallScope 中间件：

```python
class CacheMiddleware:
    def __init__(self):
        self.cache = {}

    async def on_llm_call(self, scope, next):
        key = str(scope.request.messages) + str(scope.request.temperature)
        if key in self.cache:
            scope.response = self.cache[key]
            return
        await next()
        self.cache[key] = scope.response
```

### Q9：怎么限制工具调用次数？

用 acting 中间件：

```python
class ToolQuotaMiddleware:
    def __init__(self, quota=10):
        self.quota = quota
        self.count = 0

    async def on_acting(self, scope, next):
        if self.count + len(scope.calls) > self.quota:
            scope.calls = []  # 清空本次工具调用
            scope.results = []
            return
        self.count += len(scope.calls)
        await next()
```

### Q10：跨进程恢复 run 怎么做？

1. `AgentConfig.store` 配置持久化（Runner 每步自动落盘 run 记录）
2. 工具内 `ctx.suspend(payload, {"persist": True})`
3. 恢复时 `agent.resume_run(session_id, resume_data)`——store 路线在引擎启动前加载该会话
   最新的 paused 记录，进程重启后用同一 store 新建 Agent 即可

示例：见 [12-persistence](./12-persistence.md) 的"持久化挂起 + 跨进程恢复"。

## 最佳实践

### 架构

- **小 Agent 专注**：一个 Agent 干一件事，用 create_agent_tool / Team / Org 组合
- **中间件复用**：横切关注点（日志/重试/审计）放中间件
- **策略显式**：默认 ReAct，复杂任务用 PlanExecute

### 性能

- **并发工具**：开启 `parallel_tool_calls=True`，工具标 `parallel=True`
- **后台竞速**：长任务标 `background=True`，挂载 `BackgroundTaskMiddleware(threshold_ms=...)`
- **模型分级**：研判用便宜模型，创作用强模型

### 安全

- **输入护栏**：`GuardrailMiddleware({"input": ...})` 过滤危险输入
- **工具权限**：危险工具加 `permission=...` 函数
- **HITL 审批**：转账/删除/外发等必须 `ctx.suspend`

### 可观测

- **必接 EventBus**：把事件导出到日志/监控
- **TraceRecorder**：开发期 dump 轨迹，便于复盘
- **run_id 串联**：日志中始终带 run_id / session_id / parent_run_id

### 测试

- **真实模型集成测试**：通过 `SILICONFLOW_API_KEY` / `SILICONFLOW_MODEL` 配置，不内置模拟响应
- **覆盖关键路径**：completed / failed / cancelled / paused 各测一遍
- **稳定断言**：验证事件、工具调用、状态与数据结构，避免绑定模型的固定措辞

### 反模式（避免）

- ❌ 把所有知识塞进 system_prompt（应该用 Skills）
- ❌ 在工具里吞掉异常（应该抛出，让框架决定）
- ❌ 在事件 handler 里做长任务（应该 fire-and-forget）
- ❌ 在 middleware 里改 `state.messages` 的引用（应该 append，不要替换）
- ❌ 忘记 await run（`async for` 消费完也要 await 拿结果）

## 推荐学习路径

1. [00-quickstart](./00-quickstart.md) → 跑通最小示例
2. [01-model](./01-model.md) + [02-tool](./02-tool.md) + [03-agent](./03-agent.md) → 三大件
3. [04-events](./04-events.md) → 理解事件流
4. [07-memory](./07-memory.md) + [08-middleware](./08-middleware.md) → 扩展能力
5. [16-team](./16-team.md) / [17-org](./17-org.md) / [18-superagent](./18-superagent.md) → 多 Agent

## 完整示例代码

全部示例脚本：[examples/](./examples/)

- `00_hello.py` —— 最小示例（@tool 装饰器）
- `01_real_model.py` —— 真实模型流式调用
- `02_tool_calling.py` —— 工具调用闭环（@tool 装饰器）
- `03_events_stream.py` —— 事件流订阅
- `04_memory_chat.py` —— 带记忆的对话
- `05_middleware_retry.py` —— 重试中间件
- `06_structured_output.py` —— 结构化输出
- `07_team.py` —— 团队会议
- `08_org.py` —— 主管委派
- `09_superagent.py` —— 事件驱动调度
- `10_tool_decorator.py` —— @tool 装饰器（基础类型 / Optional / Pydantic / 参数覆盖）

## 贡献

如有疑问或改进建议，参考 TS 版原仓库：https://github.com/hcglee/se-agent
