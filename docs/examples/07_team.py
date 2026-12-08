"""07 · 真实模型 Team：3 个 Agent 轮流发言（成员发言流式渲染，`── [角色] ──` 分隔）。"""
import asyncio

from _render import render_run
from se_agent import AgentConfig, SEAgent, create_siliconflow_model, create_team


def make_agent(name: str, prompt: str) -> SEAgent:
    return SEAgent(AgentConfig(
        name=name,
        system_prompt=prompt,
        model=create_siliconflow_model(),
        max_steps=2,
    ))


async def main():
    product = make_agent("product", "你是产品经理，用两句中文提出产品定位。")
    engineer = make_agent("engineer", "你是工程师，用两句中文提出技术方案。")
    designer = make_agent("designer", "你是设计师，用两句中文提出交互原则。")

    team = create_team({
        "name": "product-team",
        "members": [
            {"name": "product", "role": "产品经理", "agent": product},
            {"name": "engineer", "role": "工程师", "agent": engineer},
            {"name": "designer", "role": "设计师", "agent": designer},
        ],
        "maxRounds": 3,
    })

    run = team.run("设计一个 AI 笔记应用")
    await render_run(run, show_tools=False, show_role=True)   # 成员发言实时流式

    result = await run
    print(f"\n状态: {result['status']}，总轮数: {result['steps']}")
    if not result["transcript"] or any(t["status"] != "completed" for t in result["transcript"]):
        raise RuntimeError(f"团队运行存在未完成发言: {result.get('error')}")
    if len(result["transcript"]) < 3:
        raise AssertionError(f"期望至少 3 轮发言，实际 {len(result['transcript'])}")


if __name__ == "__main__":
    asyncio.run(main())
