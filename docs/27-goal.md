# 27 · 目标模式——goal 判定三层

> 目标模式回答"为什么干、干到什么程度算成"。框架不替你判定目标是否达成——
> 判定权按业界共识拆成三层：**可执行的先机检、语义的交独立评审、终审权在人**。
> 配套示例：[25_command_goal_demo.py](./examples/25_command_goal_demo.py)（真实模型全链路）。

## 定位分层

| 机制 | 回答 | 生命周期 |
| --- | --- | --- |
| **GoalMiddleware** | 为什么/验收标准（跨 run 锚定） | Agent 级（实例字段，进程重启即失） |
| TodoMiddleware | 怎么干/步骤（run 内执行） | run/Agent 级 |
| Memory | 历史与偏好 | 会话级 |

命名空间互不重叠：`[目标模式]`/`[目标指令]` 段落 + `goal_*` 工具前缀。

## 挂载与进入

```python
from se_agent import GoalMiddleware

agent = SEAgent(AgentConfig(..., middleware=[
    GoalMiddleware(),                                   # 挂载即用
    GoalMiddleware(goals=[{"title": "...", "criteria": ["..."]}]),  # 或构造预置
]))
await agent.run("计算 45*44 并自行验证", RunOptions(commands=["goal"]))  # 命令激活（协议 v2：不收参数，目标来自任务文本）
```

## 三个工具与状态机

| 工具 | 行为 |
| --- | --- |
| `goal_set` | 登记目标（title + criteria 逐条验收标准）；**单活跃目标**——新目标自动把旧的置 `replaced`；登记后"待登记引导"自动撤下 |
| `goal_update` | 推进 `active`/`done`/`blocked` + progress；声明 done 触发判定流水线；`confirm=true` 进入终态 |
| `goal_list` | 查看目标与验收标准 |

状态机：`active → done（完成候选）→ confirmed（终态，不可变更）`，旁路 `blocked`（受阻）、`replaced`（被替换）。

## 注入机制（每步 LLM 调用，幂等）

- **`[目标指令]`**：目标模式已开但未登记——引导模型"先调 goal_set 针对本次任务登记正式目标"；goal_set 执行后自动消失（一次性引导）
- **`[目标模式]`**：有活跃目标——渲染当前目标 + 逐条验收标准 + 完成纪律；无目标时渲染工具引导

两区块用不同 marker 判重（`append_unique_to_system`），Retry 重试不产生重复段落。

## 判定三层（业界范式）

```
goal_update(status="done")
  → ① verifier 逐条机检 criteria        任一失败 → 保持 active（机检失败不得进入完成候选）
  → ② judge 独立评审（goal + 机检证据）  revise   → 保持 active（独立评审拦截"过早宣布完成"）
  → ③ 完成候选 done                     请向用户逐条确认验收标准
  → goal_update(id, confirm=true)        confirmed 终态（不可变更）——终审权在人
```

```python
# ① 可执行验证：async (criterion) -> {passed, detail}（同步函数亦可）——机制依赖注入，零实例耦合
def verifier(criterion: str) -> dict:
    m = re.fullmatch(r"\s*(\d+)\s*[x×*]\s*(\d+)\s*=\s*(\d+)\s*", criterion)
    if not m:                                   # 非可执行断言：机检层放行，留待人工确认
        return {"passed": True, "detail": "非可执行断言，留待人工确认"}
    a, b, c = int(m[1]), int(m[2]), int(m[3])
    return {"passed": a * b == c, "detail": f"机检：{a}×{b}={a*b}"}

# ② 独立评审：async (goal, evidence) -> {verdict: pass|revise, reason}——建议用另一个无工具 agent 实例
async def judge(goal: dict, evidence: list) -> dict:
    r = await judge_agent.run(f"目标：{goal['title']}\n验收标准：{goal['criteria']}\n证据：{evidence}")
    return {"verdict": "pass" if r.output.startswith("PASS") else "revise", "reason": r.output[:160]}

goal_mw = GoalMiddleware(verifier=verifier, judge=judge)
```

| 不配置时 | 行为 |
| --- | --- |
| 无 verifier/judge | 退化为纯"自证 + 人审"（向后兼容）：done → 完成候选 → 用户逐条确认 |
| 无 verifier | 机检层跳过，直接进独立评审 |
| 两者都无且用户确认 | `confirm=true` 仍产出 confirmed 终态 |

## 为什么框架不自动判定

验收标准是自然语言，自动判定需要执行断言/跑测试/算指标——那是 eval 体系的职责。
框架能硬保证的只有**流程纪律**：验收标准每步注入（想赖都看不见标准都不行）、done 不直达
闭环（必过确认关）、机检失败与评审 revise 打回 active。模型若跳过 goal_update 直接宣布
完成，提示层软约束无法硬阻止——判定机制的工程事实：没有银弹，业界前沿是三层组合
（可执行的先执行、语义的用评审、关键的过人审）。

## 示例与测试

- 示例：[25_command_goal_demo.py](./examples/25_command_goal_demo.py)——真模型 run（goal_set 真实调用、机检+评审通过、1980/169）+ 确定性三层驱动（机检拦截 1981 → 通过 1980 → confirm 终态 → 再改被拒）
- 测试：`tests/test_command_goal.py`（confirm 终态锁定、机检失败拦截、judge revise/pass、向后兼容、同步 verifier、confirmed 渲染）
