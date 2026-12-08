"""08 · 真实模型 Org：主管通过 @成员名 委派并汇总（委派/汇报实时流式渲染）。"""
import asyncio

from _render import render_run
from se_agent import AgentConfig, SEAgent, create_org, create_siliconflow_model


def make_agent(name: str, prompt: str) -> SEAgent:
    return SEAgent(AgentConfig(
        name=name,
        system_prompt=prompt,
        model=create_siliconflow_model(),
        max_steps=3,
    ))


async def main():
    cto = make_agent(
        "cto",
        "你是 CTO。需要下属调研时，严格输出“@backend 任务”或“@frontend 任务”；"
        "已有足够汇报时，直接给出最终中文方案，不要再 @ 任何成员。",
    )
    backend = make_agent("backend", "你是后端工程师，用两句中文给出具体的数据库和 API 设计。")
    frontend = make_agent("frontend", "你是前端工程师，用两句中文给出具体页面和交互设计。")

    org = create_org({
        "name": "eng-org",
        "manager": cto,
        "reports": [
            {"name": "backend", "role": "后端工程师", "agent": backend},
            {"name": "frontend", "role": "前端工程师", "agent": frontend},
        ],
        "maxDelegations": 4,
    })

    run = org.run("做一个简单的博客系统。请通过 @backend 和 @frontend 分别完成调研设计，然后基于汇报汇总。")
    await render_run(run, show_tools=False, show_role=True)   # 主管/下属发言实时流式

    result = await run
    print("\n=== 委派记录 ===")
    for item in result["delegations"]:
        print(f"[轮 {item['round']}] 委派 → {item['assignee']}: {item['task']}")
        print(f"  状态: {item['status']}")

    if result["status"] != "completed":
        raise RuntimeError(f"Org 运行失败: {result.get('error')}")
    if not result["delegations"] or any(d["status"] != "completed" for d in result["delegations"]):
        raise AssertionError("期望至少一次成功的真实委派；请检查模型是否遵循 @成员名 协议")


if __name__ == "__main__":
    asyncio.run(main())
