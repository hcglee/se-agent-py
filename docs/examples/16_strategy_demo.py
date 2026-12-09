"""14-strategy 教程配套：编排策略——自定义策略 / 计划执行策略 / 达上限强制答复。

运行：PYTHONPATH=项目根 python3 docs/examples/16_strategy_demo.py
"""
import asyncio

from se_agent import (
    SEAgent, AgentConfig, ReActStrategy, PlanExecuteStrategy, StepDecision,
    create_siliconflow_model, text_content_of,
)
from _render import render_run


class OneShotStrategy(ReActStrategy):
    """自定义策略示例：复用 ReAct 的请求构造，但一步即完成（after_step 恒 done）。

    策略只需实现 begin / build_request / after_step——直接继承改写是推荐做法。
    """

    async def after_step(self, ctx, outcome):
        # 无论模型说什么都算终答（类型化裁决：属性访问，拼错即报错）
        return StepDecision.finish(text_content_of(outcome.response.message.content))


async def demo_one_shot() -> None:
    agent = SEAgent(AgentConfig(
        name="oneshot",
        system_prompt="你是助手，直接一句话回答。",
        model=create_siliconflow_model(),
        strategy=lambda cfg: OneShotStrategy(cfg),  # callable 工厂：构造期注入 config
        max_steps=5,
    ))
    result = await render_run_and_wait(agent.run("用一句话介绍自己"))
    assert result.status == "completed", result.error
    assert result.steps == 1, f"OneShot 应恰好 1 步，实际 {result.steps}"
    print(f"== OneShotStrategy：steps=1，status={result.status}\n")


async def demo_plan_execute() -> None:
    agent = SEAgent(AgentConfig(
        name="planner",
        system_prompt="你是项目顾问。",
        model=create_siliconflow_model(),
        strategy=lambda cfg: PlanExecuteStrategy(cfg),  # 内置：先制定计划再逐步执行
        max_steps=5,
    ))
    result = await render_run_and_wait(agent.run("给出把一个 Flask 应用迁移到 FastAPI 的两步方案"))
    assert result.status == "completed", result.error
    assert result.output.strip()
    print(f"== PlanExecuteStrategy：steps={result.steps}，status={result.status}\n")


async def demo_force_answer() -> None:
    agent = SEAgent(AgentConfig(
        name="forced",
        system_prompt="你是作家，喜欢写长文。",
        model=create_siliconflow_model(),
        max_steps=1,
        on_max_steps="force_answer",     # 达上限时不报错，强制模型给出答复
    ))
    result = await render_run_and_wait(agent.run("写一篇 500 字的秋日散文"))
    assert result.status == "completed", f"force_answer 应兜底为 completed，实际 {result.status}：{result.error}"
    assert result.output.strip()
    print(f"== on_max_steps=force_answer：status={result.status}（1 步上限下仍有输出）")


async def render_run_and_wait(run) -> object:
    await render_run(run, show_tools=False)
    return await run


async def main() -> None:
    await demo_one_shot()
    await demo_plan_execute()
    await demo_force_answer()
    print("编排策略演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
