"""22 · org 并行委派 + workspace 文件共享（17-org 教程配套）。

用真实模型验证 org 的两项能力协同工作：
1. 并行委派（fan-out/join）：架构师（主管）第一轮同时点名 @前端工程师 @后端工程师
   ——两人同时开工，全部汇报同轮回账；主管联调判定后总结
2. workspace 文件共享：主管与下属共享同一空间——下属用 ws 工具把产出写入
   workspace，主管侧直接可读；下属任务文本自动附上当前可读文件清单

运行：PYTHONPATH=项目根 python3 docs/examples/22_org_parallel.py
"""
import asyncio
import shutil

from se_agent import (
    SEAgent, AgentConfig,
    create_siliconflow_model, LocalWorkspace, create_workspace_tools,
)
from se_agent.team.org import _OrgRunImpl

WS_DIR = "/tmp/se-demo-org-ws"


async def main() -> None:
    from _render import render_run

    shutil.rmtree(WS_DIR, ignore_errors=True)
    ws = LocalWorkspace(WS_DIR)  # 主管与下属共享同一目录 = 同一空间

    def member(name: str, output_path: str, what: str) -> SEAgent:
        return SEAgent(AgentConfig(
            name=name,
            system_prompt=(
                f"你是{name}。只做两件事：1) 用 ws_write 把{what}（≤80 字）写入 {output_path}；"
                f"2) 一句话汇报已写入 {output_path}。不要写其他文件，不要反问。"
            ),
            model=create_siliconflow_model(),
            tools=create_workspace_tools(ws),
            max_steps=4,
        ))

    fe = member("前端工程师", "output/page.md", "注册页面实现说明")
    be = member("后端工程师", "output/api.md", "注册接口实现说明")

    manager = SEAgent(AgentConfig(
        name="architect",
        system_prompt="你是架构师（主管）。收到两位下属的完成汇报后进行联调判定并给出最终总结。",
        model=create_siliconflow_model(),
        max_steps=3,
    ))

    # 任务文本明确要求第一轮并行点名（fan-out），两人都完成后联调（join）
    input_text = (
        "开发用户注册功能：请先给出接口方案，然后第一轮就同时点名 @前端工程师 和 @后端工程师 "
        "并行开工（一条回复里各带一段任务：后端把注册接口实现说明写入 output/api.md，"
        "前端把注册页面实现说明写入 output/page.md）；两人都完成后进行联调判定并给出最终总结。"
    )

    impl = _OrgRunImpl({
        "name": "dev-org",
        "manager": manager,
        "reports": [
            {"name": "前端工程师", "role": "前端开发", "agent": fe},
            {"name": "后端工程师", "role": "后端开发", "agent": be},
        ],
        "maxDelegations": 3,
    }, 3, True, input_text, {"workspace": ws})

    await render_run(impl, typewriter=False)  # 多轮长流程：关闭打字机以免真实耗时失真
    result = await impl

    assert result["status"] == "completed", result
    # 并行轮次：同一轮点名 >= 2 个成员
    rounds: dict = {}
    for d in result["delegations"]:
        rounds.setdefault(d["round"], []).append(d["assignee"])
    parallel_rounds = sorted(r for r, names in rounds.items() if len(names) >= 2)
    assert parallel_rounds, f"应存在并行委派轮次（fan-out），实际：{rounds}"
    # 共享空间产出：两位下属的文件主管侧直接可读
    files = await ws.list()
    assert "output/api.md" in files and "output/page.md" in files, f"共享空间产出缺失：{files}"

    print(f"== 委派轮次：{rounds}", flush=True)
    print(f"== 并行轮次（fan-out）：第 {parallel_rounds} 轮", flush=True)
    print(f"== 共享空间产出（join 后主管直接可读）：{files}", flush=True)
    print(f"== 最终总结：{(result['output'] or '')[:80]}…", flush=True)
    print("org 并行委派 + workspace 演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
