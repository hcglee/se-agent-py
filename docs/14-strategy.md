# 14 · 编排策略

> 编排策略（OrchestrationStrategy）决定 Agent 怎么"思考"。se-agent 默认 ReAct，另有 PlanExecute 可选。

## OrchestrationStrategy 协议

```python
class OrchestrationStrategy(ABC):
    @property
    def name(self) -> str: ...

    async def begin(self, ctx: StrategyContext, input: RunInput) -> None:
        """run 开始时调用：初始化 state.messages"""

    async def build_request(self, ctx: StrategyContext) -> LLMRequest:
        """每次模型调用前构造请求"""

    async def after_step(self, ctx: StrategyContext, outcome: StepOutcome) -> StepDecision:
        """每步结束后决策：StepDecision.cont() 继续 或 StepDecision.finish(output) 结束"""
```

> `StepDecision` 是类型化裁决（`dataclass(frozen=True)`）：属性访问 `decision.done` / `decision.output`，
> 字段拼错在静态检查期即报错，不会像字符串键 dict 那样运行期静默失配。

## ReActStrategy —— 默认策略

ReAct = Reason + Act 循环：

```
思考 → 调用工具 → 观察结果 → 再思考 → ... → 给出答案
```

特点：
- 模型有 tool_calls → 继续执行工具
- 模型无 tool_calls（finish_reason=stop） → 输出即最终答案

```python
from se_agent import ReActStrategy, SEAgent, AgentConfig

# 显式指定（默认就是这个）
agent = SEAgent(AgentConfig(..., strategy=ReActStrategy(config)))
```

实际上不传 `strategy` 字段，Agent 就默认 ReAct。

## PlanExecuteStrategy —— 计划执行

先输出计划，再逐步执行：

```python
from se_agent import PlanExecuteStrategy

agent = SEAgent(AgentConfig(..., strategy=PlanExecuteStrategy(config)))
```

行为：
1. 第一步：模型只输出计划（不调用工具），每行 `- ` 开头
2. 第二步起：提示模型"开始执行第一步"
3. 模型逐步调用工具
4. 当模型不再以 `- ` 开头响应 → 任务完成

适合：
- 多步骤复杂任务
- 需要用户审阅计划再执行
- 减少 LLM 走偏

## 自定义策略

```python
from se_agent.core.types.run import OrchestrationStrategy, StrategyContext, StepOutcome, StepDecision
from se_agent.core.types.llm import LLMRequest, ChatMessage
from se_agent.core.types.content import text_content_of


class CautiousStrategy:
    """谨慎策略：每次工具调用前先让模型确认。"""

    name = "cautious"

    def __init__(self, config):
        self._config = config

    async def begin(self, ctx, input):
        ctx.state.messages = [
            ChatMessage(role="system", content=self._config.system_prompt),
            ChatMessage(role="user", content=input),
        ]

    async def build_request(self, ctx):
        return LLMRequest(
            messages=ctx.state.messages,
            tools=ctx.tools.schemas(),
        )

    async def after_step(self, ctx, outcome):
        tcs = outcome.response.message.tool_calls
        if tcs:
            # 在工具执行后再思考一次（已经执行完了）
            ctx.state.messages.append(ChatMessage(
                role="user",
                content="请评估上一步的工具结果是否符合预期，再决定下一步",
            ))
            return StepDecision.cont()
        return StepDecision.finish(text_content_of(outcome.response.message.content))


agent = SEAgent(AgentConfig(..., strategy=CautiousStrategy(config)))
```

## 工厂形式

`strategy` 字段也接受工厂函数：

```python
def make_strategy(config):
    return ReActStrategy(config)


agent = SEAgent(AgentConfig(..., strategy=make_strategy))
```

## StrategyContext

```python
ctx.state     # AgentState（messages / step / data / pending）
ctx.run       # RunContext
ctx.tools     # ToolRegistry（可调用 schemas() 拿 ToolSchema 列表）
```

## 完整示例：反思策略

让模型每步结束后反思：

```python
from se_agent.core.types.llm import LLMRequest, ChatMessage
from se_agent.core.types.content import text_content_of
from se_agent.core.types.run import StepDecision


class ReflectionStrategy:
    name = "reflection"

    def __init__(self, config):
        self._config = config
        self._reflection_count = 0

    async def begin(self, ctx, input):
        ctx.state.messages = [
            ChatMessage(role="system", content=self._config.system_prompt),
            ChatMessage(role="user", content=input),
        ]

    async def build_request(self, ctx):
        return LLMRequest(
            messages=ctx.state.messages,
            tools=ctx.tools.schemas(),
        )

    async def after_step(self, ctx, outcome):
        self._reflection_count += 1
        tcs = outcome.response.message.tool_calls

        if tcs:
            return StepDecision.cont()

        # 文本响应：每 2 步反思一次
        if self._reflection_count % 2 == 0:
            ctx.state.messages.append(ChatMessage(
                role="user",
                content="请反思你的回答：1) 是否完整 2) 是否准确 3) 可以如何改进",
            ))
            return StepDecision.cont()

        return StepDecision.finish(text_content_of(outcome.response.message.content))
```

## 选择建议

| 场景 | 推荐策略 |
|---|---|
| 简单工具调用 | ReAct（默认） |
| 复杂多步任务 | PlanExecute |
| 需要中间反思 | 自定义 Reflection |
| 高风险操作 | 自定义 Cautious |

## 与中间件的关系

策略和中间件**互补**：
- **策略**决定**做什么**（下一步调用什么、何时结束）
- **中间件**决定**怎么做**（请求前/后加工、工具执行前后拦截）

两者可组合：

```python
agent = SEAgent(AgentConfig(
    ...,
    strategy=PlanExecuteStrategy(config),
    middleware=[LoggingMiddleware(), MemoryMiddleware()],
))
```

下一篇：[15 · create_agent_tool —— 子 Agent 嵌套](./15-agent-tool.md)
