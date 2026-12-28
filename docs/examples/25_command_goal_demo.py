"""25_command_goal_demo.py —— 命令协议 v2：命令与 prompt 彻底分离（真模型）。

演示五件事（SE_API_KEY/SE_MODEL/SE_BASE_URL 走环境变量，Key 不落盘）：
1. 命令只走第二参数通道：RunOptions(commands=["help"])——输入里的 "/xxx" 只是普通任务文本，
   命令检测是应用层职责（协议 v2 已废除输入混排）
2. 结构化命令参数：{"name": "skill", "args": "calc-verify"}——SkillMiddleware 自管 /skill
3. 纯命令名激活目标模式：commands=["goal"]——目标来自本次任务文本，GoalMiddleware 自管 /goal
4. 命令 = 独立信息进 loop：每条命令渲染成独立 user 消息（[斜杠命令] /xxx）先于任务消息落栈
5. goal 判定三层（业界范式，GoalMiddleware(verifier=..., judge=...)）：可执行验证 verifier
   （算式断言逐条机检）→ 独立评审 judge（另一个无工具 SEAgent 实例按 rubric 评审）→
   用户终审 confirm=true（confirmed 终态不可变更）；另附一段不走模型的确定性三层驱动

运行：
PYTHONPATH=/workspace SE_API_KEY=... SE_MODEL=zai-org/GLM-5.3-Flash \
SE_BASE_URL=https://api.siliconflow.cn/v1 python3 -u docs/examples/25_command_goal_demo.py
"""
import asyncio
import re

from se_agent import (
    AgentConfig,
    CommandMiddleware,
    GoalMiddleware,
    RunOptions,
    SEAgent,
    SkillMiddleware,
    create_siliconflow_model,
    discover_commands,
)


class _Skill:
    def __init__(self, name: str, description: str, instructions: str):
        self.name = name
        self.description = description
        self.instructions = instructions


async def collect_tool_names(run) -> list:
    names = []
    async for ev in run:  # run 结束后重放事件缓冲
        if getattr(ev, "type", "") == "tool_call_started":
            names.append(getattr(ev.call, "name", "?"))
    return names


async def main() -> None:
    skill = _Skill(
        "calc-verify",
        "计算与验证纪律",
        "1. 先给出算式与结果；2. 用另一种方法（如反向运算）独立验证；3. 明确展示两步过程。",
    )
    # —— goal 判定三层（业界范式：可执行的先机检，语义评审交独立评审员，终审在人）——
    def _arith_verifier(criterion: str) -> dict:
        m = re.fullmatch(r"\s*(\d+)\s*[x×*]\s*(\d+)\s*=\s*(\d+)\s*", str(criterion))
        if not m:  # 非算式断言：机检层放行，留待人工确认（业界口径：机检覆盖薄的意图）
            return {"passed": True, "detail": "非可执行断言，留待人工确认"}
        a, b, c = int(m.group(1)), int(m.group(2)), int(m.group(3))
        ok = a * b == c
        return {"passed": ok, "detail": f"机检：{a}×{b}={a * b}，断言{'成立' if ok else '不成立'}"}

    judge_agent = SEAgent(AgentConfig(  # 独立评审员：无工具、只做判定
        name="goal-judge",
        system_prompt="你是独立评审员，评审的是目标定义与证据链的完备性，不是重算答案。"
        "若验收标准明确、机器验证证据未显示断言失败（含'非可执行断言，留待人工确认'的情形），判 PASS；"
        "仅当验收标准含糊、自相矛盾或证据显示断言不成立时判 REVISE。只回答一行：PASS：理由，或 REVISE：理由。",
        model=create_siliconflow_model(),
        max_steps=2,
        middleware=[],
    ))

    async def _judge(goal: dict, evidence: list) -> dict:
        prompt = (
            f"目标：{goal['title']}\n验收标准：\n- " + "\n- ".join(goal["criteria"])
            + "\n机器验证证据：\n- " + ("\n- ".join(evidence) if evidence else "（未配置验证器）")
            + "\n请评审验收标准是否明确、证据是否支撑完成声明。"
        )
        r = await judge_agent.run(prompt)
        text = str(r.output or "").strip()
        return {"verdict": "pass" if text.upper().startswith("PASS") else "revise", "reason": text[:160]}

    goal_mw = GoalMiddleware(verifier=_arith_verifier, judge=_judge)

    agent = SEAgent(AgentConfig(
        name="cmd-goal-demo",
        system_prompt="你是严谨的计算助手。遵守 system 中注入的全部指令区块与命令消息。",
        model=create_siliconflow_model(),
        max_steps=10,
        middleware=[
            CommandMiddleware(),              # 命令协议层：local 内置 + 路由（无命令时零开销透传）
            SkillMiddleware(skills=[skill]),  # 自管 /skill
            goal_mw,                          # 自管 /goal；判定三层：机检 + 独立评审 + 用户终审
        ],
    ))

    # 0) 命令目录探测（框架机制，前端选择器数据源）：三种输入同源同格式
    catalog = agent.commands  # 等价 discover_commands(agent) / discover_commands(config) / discover_commands([...])
    assert catalog["version"] == 1
    assert {c["name"] for c in catalog["commands"]} >= {"help", "skill", "goal"}
    assert all(set(c) == {"name", "description", "kind", "owner", "usage"} for c in catalog["commands"])
    import json

    print("== 0) agent.commands 命令目录探测（JSON-safe 固定格式）：")
    print(json.dumps(catalog, ensure_ascii=False, indent=2), "\n")

    # 1) local：commands=["help"] + 空任务 → 短路（不产生任何 LLM 调用）
    r1 = await agent.run("", RunOptions(commands=["help"]))
    assert r1.status == "completed" and r1.steps == 0, (r1.status, r1.error)
    assert "/goal" in r1.output and "/skill" in r1.output and "处理" in r1.output
    print("== 1) commands=['help']（local 短路，steps=0；路由命令出现在列表中）")
    print(r1.output, "\n")

    # 2) 结构化命令：{"name": "skill", "args": "calc-verify"}——任务文本与命令彻底分离
    r2 = await agent.run("计算 37*73", RunOptions(commands=[{"name": "skill", "args": "calc-verify"}]))
    assert r2.status == "completed", r2.error
    assert "2701" in r2.output, f"应给出 37*73=2701，实际输出：{r2.output[:200]}"
    print("== 2) {'name':'skill','args':'calc-verify'}（SkillMiddleware 路由）→",
          r2.output.strip().replace("\n", " | ")[:150], "\n")

    # 3) 纯命令名：commands=["goal"]——目标来自任务文本，GoalMiddleware 引导 goal_set 登记
    run3 = agent.run("计算 45*44 并自行验证\n完成后汇报结果", RunOptions(commands=["goal"]))
    r3 = await run3
    names3 = await collect_tool_names(run3)
    assert r3.status == "completed", r3.error
    assert "goal_set" in names3, f"模型应调用 goal_set 登记目标，实际工具调用：{names3}"
    assert "1980" in r3.output, f"应给出 45*44=1980，实际输出：{r3.output[:200]}"
    print("== 3) commands=['goal']（GoalMiddleware 路由）→ goal_set 已调用，输出含 1980\n")

    # 4) 同款协议再来一发：commands=["goal"] + 不同任务
    run4 = agent.run("计算 13*13", RunOptions(commands=["goal"]))
    r4 = await run4
    names4 = await collect_tool_names(run4)
    assert r4.status == "completed", r4.error
    assert "goal_set" in names4, f"模型应调用 goal_set 登记目标，实际工具调用：{names4}"
    assert "169" in r4.output, f"应给出 13*13=169，实际输出：{r4.output[:200]}"
    print("== 4) commands=['goal']（任务：计算 13*13）→ goal_set 已调用，输出含 169")

    # 5) 判定三层直接驱动（确定性，不走模型）：机检拦截 → 机检通过 → confirm 终态 → 锁定
    demo_mw = GoalMiddleware(verifier=_arith_verifier)  # 仅机检层：评审层在模型 run 中已演示
    upd = next(t for t in demo_mw.tools if t.name == "goal_update")
    gid = demo_mw._add("演示目标", ["45*44=1981"])  # 故意写错的断言
    m1 = await upd.execute({"id": gid, "status": "done"}, None)
    assert "机器验证未通过" in m1 and demo_mw._goals[0]["status"] == "active"
    demo_mw._goals[0]["criteria"] = ["45*44=1980"]
    m2 = await upd.execute({"id": gid, "status": "done"}, None)
    assert "机器验证全部通过" in m2 and demo_mw._goals[0]["status"] == "done"
    m3 = await upd.execute({"id": gid, "confirm": True}, None)
    assert "终态" in m3 and demo_mw._goals[0]["status"] == "confirmed"
    m4 = await upd.execute({"id": gid, "status": "blocked"}, None)
    assert "不可变更" in m4 and demo_mw._goals[0]["status"] == "confirmed"
    print("== 5) 判定三层（确定性）：机检拦截 1981 → 机检通过 1980 → confirm 终态 → 不可变更\n")

    print(f"== 附：模型驱动 run 的目标终态：{[(g['id'], g['status']) for g in goal_mw._goals]}")

    print("\n结论：goal 判定三层落地——verifier 机检可执行断言（失败拦截，不得进入完成候选）、"
          "judge 独立评审（revise 拦截）、confirm 用户终审（confirmed 终态不可变更）；"
          "命令只走 RunOptions.commands 第二参数通道（字符串=命令名，结构化=命令名+参数）。")


if __name__ == "__main__":
    asyncio.run(main())
