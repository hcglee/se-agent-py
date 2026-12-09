"""mini_strategy.py —— 最小 OrchestrationStrategy 教学复现（约 130 行，零依赖）。

把 se-agent 压缩到只剩「引擎循环 + 三钩子」这个统一范式的骨架：
- 不用 pydantic、不用真实 LLM（脚本化假模型，输出 100% 确定）
- 不含事件流 / 持久化 / 中间件 / 工具真实执行——那些都与「范式统一」无关

核心命题：ReAct、Plan-Execute、One-Shot 三种范式，
差异只是同一个三钩子契约的三种实现；引擎一行不用改。

运行：python3 docs/examples/mini_strategy.py
"""
import asyncio
from dataclasses import dataclass

# ============================================================
# 1. 契约层（对应 se_agent/core/types/run.py L75-L104）
# ============================================================

class StepOutcome:
    """一步的产物：模型这次说了什么、想调什么工具。"""

    def __init__(self, text: str, tool_calls: list):
        self.text = text
        self.tool_calls = tool_calls


@dataclass(frozen=True)
class StepDecision:
    """after_step 的类型化裁决（对应 se_agent/core/types/run.py 的 StepDecision）：
    done=False 继续下一步；done=True 以 output 收尾。
    属性访问契约——字段拼错在静态检查期即报错，而非运行期静默继续。"""

    done: bool
    output: str | None = None

    @classmethod
    def cont(cls) -> "StepDecision":
        return cls(False)

    @classmethod
    def finish(cls, output: str) -> "StepDecision":
        return cls(True, output)


class StrategyContext:
    """策略能看到的全部世界（对应 StrategyContext Protocol）。
    messages 就是「对话状态」——策略改写范式的唯一通道。"""

    def __init__(self):
        self.messages: list = []
        self.tools: list = ["search"]


# ============================================================
# 2. 三个钩子 = 三种范式（对应 strategies/react_strategy.py 等）
#    每个策略只需回答三个问题：
#    ① begin          开局消息栈怎么摆
#    ② build_request  这一步拿什么去问模型
#    ③ after_step     看完这步输出：继续，还是结束？
# ============================================================

class ReActStrategy:
    """边想边做：有工具调用就继续，纯文本就是终答。"""
    name = "react"

    async def begin(self, ctx, input):
        ctx.messages = [
            {"role": "system", "content": "你是助手"},
            {"role": "user", "content": input},
        ]

    async def build_request(self, ctx):
        return {"messages": ctx.messages, "tools": ctx.tools}

    async def after_step(self, ctx, outcome):
        if outcome.tool_calls:
            return StepDecision.cont()                     # 有动作 → 回来继续
        return StepDecision.finish(outcome.text)           # 纯文本 → 终答


class PlanExecuteStrategy(ReActStrategy):
    """先计划后执行：只改 begin 和 after_step，build_request 原样继承。"""
    name = "plan-execute"

    async def begin(self, ctx, input):
        await super().begin(ctx, input)
        ctx.messages[0]["content"] += "\n[要求] 先输出 '- ' 开头的分步计划"

    async def after_step(self, ctx, outcome):
        if outcome.tool_calls:
            return StepDecision.cont()
        if outcome.text.lstrip().startswith("-"):
            # 计划文本 → 注入「开始执行」，驱动模型进入执行阶段
            ctx.messages.append({"role": "user", "content": "计划已明确，开始执行"})
            return StepDecision.cont()
        return StepDecision.finish(outcome.text)


class OneShotStrategy(ReActStrategy):
    """单步智能体：无论模型说什么，一步即终。"""
    name = "one-shot"

    async def after_step(self, ctx, outcome):
        return StepDecision.finish(outcome.text)


# ============================================================
# 3. 引擎（对应 runtime/runner.py 主循环 L685-L754）
#    真实框架的循环里还有：inject 插话 / abort 取消 / 事件发射 /
#    持久化 / 挂起恢复 / 工具真实执行……全部与范式无关，这里删掉，
#    只保留调用策略的两个「插槽」。
# ============================================================

MAX_STEPS = 3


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
        outcome = await model.call(request)                   #   （真实框架：call_llm + 执行工具）
        ctx.messages.append({"role": "assistant", "content": outcome.text})

        decision = await strategy.after_step(ctx, outcome)    # ← 插槽③（每步）
        mark = "→ 结束" if decision.done else "→ 继续"
        print(f"    step{step} after_step {mark}  (模型说: {outcome.text[:24]!r})")
        if decision.done:
            return decision.output


# ============================================================
# 4. 假模型：脚本化响应，让演示 100% 确定（对应 create_siliconflow_model）
# ============================================================

class FakeModel:
    def __init__(self, script: list, forced_reply: str):
        self.script = script                # 正常路径按序吐出
        self.forced_reply = forced_reply    # 请求被剥掉工具时（引擎强制收尾）

    async def call(self, request):
        if request.get("tools") is None:
            return StepOutcome(self.forced_reply, [])
        return self.script.pop(0)


async def demo(name, strategy, script, forced_reply="时间不够，先给已有结论"):
    model = FakeModel(script, forced_reply)
    print(f"\n== {name}")
    output = await run(strategy, model, "帮我调研 X")
    print(f"    终态输出: {output!r}")


async def main():
    # A. ReAct：查一下 → 给答案（2 步）
    await demo("A. ReAct 范式", ReActStrategy(), [
        StepOutcome("让我查一下", tool_calls=[("search", {})]),
        StepOutcome("答案是 42", tool_calls=[]),
    ])

    # B. Plan-Execute：先计划 → 注入「开始执行」→ 查 → 总结（3 步）
    await demo("B. Plan-Execute 范式", PlanExecuteStrategy(), [
        StepOutcome("- 查资料\n- 做总结", tool_calls=[]),       # 计划文本
        StepOutcome("查到了", tool_calls=[("search", {})]),     # 执行
        StepOutcome("总结完毕", tool_calls=[]),                 # 终答
    ])

    # C. One-Shot：一步完成（1 步）
    await demo("C. One-Shot 范式", OneShotStrategy(), [
        StepOutcome("直接回答", tool_calls=[]),
    ])

    # D. 引擎机制兜底：ReAct 死循环工具调用 → force_answer 强制收尾（与策略无关！）
    await demo("D. max_steps 强制收尾（引擎机制，策略无感知）", ReActStrategy(), [
        StepOutcome("继续查", tool_calls=[("search", {})]) for _ in range(10)
    ])

    print("\n结论：三种范式 + 引擎兜底，跑在同一个循环里。"
          "范式差异 = 三个钩子的实现差异；引擎一行未改。")


if __name__ == "__main__":
    asyncio.run(main())
