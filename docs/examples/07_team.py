"""07 · 真实模型 Team：3 个 Agent 轮流发言。"""
import asyncio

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

    result = await team.run("设计一个 AI 笔记应用")
    print("=== 会议记录 ===")
    for item in result["transcript"]:
        print(f"[轮 {item['round']}] {item['speaker']} ({item['role']}):")
        print(f"  {item['content']}\n")

    print(f"状态: {result['status']}")
    print(f"总轮数: {result['steps']}")
    if not result["transcript"] or any(t["status"] != "completed" for t in result["transcript"]):
        raise RuntimeError(f"团队运行存在未完成发言: {result.get('error')}")


if __name__ == "__main__":
    asyncio.run(main())
