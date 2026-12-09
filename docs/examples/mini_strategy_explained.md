# OrchestrationStrategy 最小解释——范式统一是怎么发生的

> 配套脚本：[mini_strategy.py](./mini_strategy.py)（约 130 行、零依赖、无 API key，输出 100% 确定）
> 运行：`python3 docs/examples/mini_strategy.py`

## 一句话

**引擎独占 `while True` 循环和一切运行机制；策略只实现三个钩子；任何 Agent 范式（ReAct / Plan-Execute / One-Shot / 你自定义的）= 同一个三钩子契约的三种填法。**

## 1. 引擎只有两个插槽

把真实框架里与范式无关的东西（事件流、持久化、中间件、工具真实执行、权限、挂起恢复）全部剥掉，剩下的核心循环只有 15 行：

```python
async def run(strategy, model, input) -> str:
    ctx = StrategyContext()
    await strategy.begin(ctx, input)                          # ← 插槽①（只调一次）

    step = 0
    while True:                                               # 引擎独占循环
        if step >= MAX_STEPS:                                 # 引擎级兜底：强制收尾
            outcome = await model.call({"messages": ctx.messages, "tools": None})
            return f"[force_answer] {outcome.text}"

        step += 1
        request = await strategy.build_request(ctx)           # ← 插槽②（每步）
        outcome = await model.call(request)                   #   问模型
        ctx.messages.append({"role": "assistant", "content": outcome.text})

        decision = await strategy.after_step(ctx, outcome)    # ← 插槽③（每步）
        if decision.done:
            return decision.output
```

引擎对"范式"一无所知——它只知道：开局问一次 `begin`，每步问 `build_request` 要请求、把响应交给 `after_step` 裁决。**续停的决定权完全在策略手里**（`decision.done`），引擎只是执行者。

## 2. 策略 = 三个钩子的三种填法

每个策略回答三个问题：

| 钩子 | 问题 | ReAct | Plan-Execute | One-Shot |
| --- | --- | --- | --- | --- |
| ① `begin` | 开局消息栈怎么摆？ | system + user | system **追加"先出计划"指令** | 继承 ReAct |
| ② `build_request` | 这一步拿什么问模型？ | messages + tools | **原样继承** | 原样继承 |
| ③ `after_step` | 看完这步：继续还是结束？ | 有 tool_calls → 继续；纯文本 → 终答 | 计划文本（`-` 开头）→ **注入"开始执行"** 后继续；工具调用 → 继续；其余 → 终答 | **恒 `done: true`** |

看三个 `after_step` 的差异有多小（mini_strategy.py 全文）：

```python
# ReAct：边想边做
async def after_step(self, ctx, outcome):
    if outcome.tool_calls:
        return StepDecision.cont()                   # 有动作 → 回来继续
    return StepDecision.finish(outcome.text)         # 纯文本 → 终答

# One-Shot：一步即终
async def after_step(self, ctx, outcome):
    return StepDecision.finish(outcome.text)         # 无论模型说什么

# Plan-Execute：在 ReAct 基础上插入"计划→执行"的状态迁移
async def after_step(self, ctx, outcome):
    if outcome.tool_calls:
        return StepDecision.cont()
    if outcome.text.lstrip().startswith("-"):
        ctx.messages.append({"role": "user", "content": "计划已明确，开始执行"})
        return StepDecision.cont()                   # 计划文本 → 催执行 → 继续
    return StepDecision.finish(outcome.text)
```

`StepDecision` 是 `dataclass(frozen=True)` 的类型化裁决：`done: bool` + `output: str | None`，
外加两个语义构造器 `cont()`（继续）/ `finish(output)`（收尾）。

**所谓"不同范式"，就是对 `after_step` 里"什么时候算干完了"这个问题的不同回答。** Plan-Execute 多做了一件事：通过 `ctx.messages`（策略唯一可写的状态通道）往对话里注入"开始执行"，从而扭动模型的行为。

## 3. 关键性质：机制归引擎，写一次全体生效

脚本 D 演示了这一点：ReAct 策略的假模型脚本里塞了 10 条"继续查"（永远想调工具），策略自己会死循环——但 `max_steps` 强制收尾是**引擎的机制**，策略毫不知情：

```
== D. max_steps 强制收尾（引擎机制，策略无感知）
    step1 after_step → 继续  (模型说: '继续查')
    step2 after_step → 继续  (模型说: '继续查')
    step3 after_step → 继续  (模型说: '继续查')
    终态输出: '[force_answer] 时间不够，先给已有结论'
```

注意 `force_answer` 的实现方式：引擎自己调 `build_request`（复用策略的请求构造！），只是把 `tools` 剥掉再问一次。**不需要每个策略自己实现兜底**。真实框架里同理：inject 插话、abort 取消、事件发射、每步持久化、挂起恢复——全部写在引擎循环里，对所有范式生效。

## 4. 完整运行输出（真实结果）

```
== A. ReAct 范式
    step1 after_step → 继续  (模型说: '让我查一下')
    step2 after_step → 结束  (模型说: '答案是 42')
    终态输出: '答案是 42'

== B. Plan-Execute 范式
    step1 after_step → 继续  (模型说: '- 查资料\n- 做总结')
    step2 after_step → 继续  (模型说: '查到了')
    step3 after_step → 结束  (模型说: '总结完毕')
    终态输出: '总结完毕'

== C. One-Shot 范式
    step1 after_step → 结束  (模型说: '直接回答')
    终态输出: '直接回答'
```

三种范式跑在**同一个引擎、同一套假模型**上，唯一变量是策略类——这就是"统一"。

## 5. mini ↔ 真实代码映射

| mini 概念 | 真实实现 |
| --- | --- |
| `StrategyContext`（state/messages + tools） | [core/types/run.py L75-78](../../se_agent/core/types/run.py#L75-L78) |
| `StepOutcome`（response + tool_results） | [core/types/run.py L81-84](../../se_agent/core/types/run.py#L81-L84) |
| `decision`（`StepDecision.done/.output`） | `StepDecision` 类型化裁决，[core/types/run.py](../../se_agent/core/types/run.py) |
| 三钩子契约 `OrchestrationStrategy` | [core/types/run.py L90-104](../../se_agent/core/types/run.py#L90-L104)（ABC 强制三个钩子必须实现） |
| `run()` 主循环 | [runtime/runner.py L685-754](../../se_agent/runtime/runner.py#L685-L754)——三个插槽调用点：begin [L682](../../se_agent/runtime/runner.py#L682)、build_request [L709](../../se_agent/runtime/runner.py#L709)、after_step [L748-750](../../se_agent/runtime/runner.py#L748-L750) |
| `FakeModel.call` | 真实是 `call_llm` + 中间件洋葱链（`on_llm_call` 可改写请求，如强制 tool_choice） |
| 被剥掉的"与范式无关"的机制 | inject [L687](../../se_agent/runtime/runner.py#L687)、abort [L691](../../se_agent/runtime/runner.py#L691)、interrupt [L694](../../se_agent/runtime/runner.py#L694)、force_answer [L697-705](../../se_agent/runtime/runner.py#L697-L705)、工具执行与挂起 [L740-744](../../se_agent/runtime/runner.py#L740-L744)、持久化 [L752](../../se_agent/runtime/runner.py#L752) |
| ReActStrategy | [react_strategy.py](../../se_agent/runtime/strategies/react_strategy.py) |
| PlanExecuteStrategy | [plan_execute_strategy.py](../../se_agent/runtime/strategies/plan_execute_strategy.py) |
| 自定义策略实例 | [16_strategy_demo.py](./16_strategy_demo.py)（OneShot / PlanExecute / force_answer 真实模型版） |

## 6. 被刻意剥掉的东西（以及为什么它们不影响统一性）

| 剥掉的机制 | 属于谁的职责 | 对范式统一的影响 |
| --- | --- | --- |
| 事件发射 / 流式渲染 | 引擎 | 无——任何范式的事件流形态一致 |
| 持久化 / 断点重放 | 引擎 | 无——任何范式的 run 都可暂停恢复 |
| 工具真实执行 / 权限 | 引擎（ToolExecutor） | 无——策略只见 `outcome.tool_calls`，不碰执行 |
| 中间件洋葱链 | 引擎（包住每次 LLM 调用） | 无——`build_request` 产物先过中间件再发 |
| 挂起 / 注入 / 取消 | 引擎循环边界 | 无——见第 3 节 |

**心智模型**：`OrchestrationStrategy` 是一台"范式转换器"——引擎出厂时只会跑一种通用循环，策略把任意范式（ReAct/计划执行/单步/你发明的）翻译成这个循环能理解的三个函数。引擎加新机制 = 所有范式白得；你加新范式 = 引擎所有机制白得。

## 7. 设计取舍：decision 从字符串键 dict 改为类型化 StepDecision

**历史**：本框架曾对齐 TS 版公开 API，decision 用字符串键 dict（`StrategyDecision = Dict[str, Any]`）。这个契约是弱契约：

- 键名拼错（如 `{"Done": True}`）不会有任何报错，`decision.get("done")` 静默返回 `False` → 循环空转到 max_steps
- IDE 与类型检查器帮不上忙：`Dict[str, Any]` 什么都能塞

**已改为类型化裁决**（[core/types/run.py](../../se_agent/core/types/run.py)）：

```python
@dataclass(frozen=True)
class StepDecision:
    """after_step 的类型化裁决：done=False 继续下一步；done=True 以 output 收尾。"""
    done: bool
    output: Optional[str] = None

    @classmethod
    def cont(cls) -> "StepDecision":
        return cls(False)

    @classmethod
    def finish(cls, output: str) -> "StepDecision":
        return cls(True, output)
```

改动内容：

| 位置 | 之前 | 现在 |
| --- | --- | --- |
| 契约（run.py） | `StrategyDecision = Dict[str, Any]` | `StepDecision` dataclass，ABC 签名 `-> StepDecision` |
| 引擎（runner.py） | `if decision.get("done"): finish(decision.get("output", ""))` | `if decision.done: finish(decision.output or "")` |
| ReAct / PlanExecute | `return {"done": False}` / `{"done": True, "output": text}` | `StepDecision.cont()` / `StepDecision.finish(text)` |
| 自定义策略示例（16） | `return {"done": True}` | `StepDecision.finish(text_content_of(...))` |

收益：

1. **属性访问**——`decision.done` / `decision.output`，IDE 全程可查、字段拼错即报错
2. **语义构造器**——`cont()` / `finish(output)` 让策略代码读起来就是"继续 / 收尾"两句话
3. **`frozen=True`**——裁决不可变，引擎拿到后不会被中途篡改

代价：新增字段需要改 `StepDecision` 定义。但裁决本身就是引擎与策略之间的封闭协议（只有 done/output 两个问题），封闭反而比开放更符合它的职责——需要携带额外数据时，正确通道是 `ctx.state.data` 或事件，而不是往裁决里塞。
