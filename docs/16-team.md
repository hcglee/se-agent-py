# 16 · Team —— 团队会议

> `create_team` 把多个 Agent 组成"会议"：成员轮流发言、互相回应、共同推动任务。

## 概念

```
Team.run("做一个产品方案")
  ├── 第1轮：产品 Agent 发言
  ├── 第2轮：技术 Agent 回应
  ├── 第3轮：设计 Agent 补充
  ├── ...
  └── 终态：stopWhen 触发 或达到 maxRounds
```

每轮：
1. 选人策略决定下一位发言者
2. 该成员的 Agent 收到完整会议记录作为输入
3. 成员输出（一段文本）追加到会议记录
4. 检查终止条件

## 快速上手

```python
from se_agent import SEAgent, AgentConfig, create_team

product = SEAgent(AgentConfig(name="product", system_prompt="你是产品经理", model=model))
engineer = SEAgent(AgentConfig(name="engineer", system_prompt="你是工程师", model=model))
designer = SEAgent(AgentConfig(name="designer", system_prompt="你是设计师", model=model))

team = create_team({
    "name": "product-team",
    "members": [
        {"name": "product", "role": "产品经理", "agent": product},
        {"name": "engineer", "role": "工程师", "agent": engineer},
        {"name": "designer", "role": "设计师", "agent": designer},
    ],
    "maxRounds": 6,
})

result = await team.run("设计一个 AI 笔记应用")

print(result["transcript"])  # 完整会议记录
print(result["output"])      # 最后一轮发言
print(result["status"])      # completed | max_steps | cancelled | failed
```

## create_team 选项

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | `str` | — | 团队名 |
| `members` | `list[MemberSpec]` | — | 成员列表（至少 1 个，名字唯一） |
| `maxRounds` | `int` | `8` | 最大轮数 |
| `turnPolicy` | `TurnPolicy` | `{"type": "round_robin"}` | 选人策略 |
| `stopWhen` | `(transcript, round) -> bool` | `None` | 终止条件 |

### MemberSpec

```python
{
    "name": "product",         # 唯一名
    "role": "产品经理",         # 角色（注入到成员的输入中）
    "agent": SEAgent(...),     # Agent 实例
}
```

## 选人策略（turnPolicy）

### round_robin（默认）

按成员列表顺序轮流：

```python
{"type": "round_robin"}
# 第1轮: members[0], 第2轮: members[1], ..., 第N轮: members[(N-1) % len]
```

### custom

自定义选人函数：

```python
async def select(ctx):
    """ctx: {task, members, transcript, round, signal}"""
    if ctx["round"] == 1:
        return "product"    # 首轮必须产品经理
    if "技术风险" in ctx["transcript"][-1]["content"]:
        return "engineer"
    return "designer"


team = create_team({
    # name / members / maxRounds 等沿用上面的配置
    "turnPolicy": {"type": "custom", "select": select},
})
```

### selector（主持人模型）

让 LLM 决定下一位发言者（Python 版简化为轮转回退）：

```python
{"type": "selector"}
```

## 终止条件（stopWhen）

```python
def stop_when(transcript, round):
    if round >= 4 and "达成共识" in transcript[-1]["content"]:
        return True
    return False


# team_options 包含 name / members 等必填配置
team = create_team({**team_options, "stopWhen": stop_when})
```

## 返回结构

```python
{
    "run_id": "...",
    "status": "completed",           # completed | max_steps | cancelled | failed
    "output": "最后一轮发言内容",
    "error": None,
    "steps": 6,                       # 实际轮数
    "usage": {"prompt_tokens": ..., "completion_tokens": ..., "total_tokens": ...},
    "transcript": [
        {"speaker": "product", "role": "产品经理", "content": "...", "round": 1, "status": "completed"},
        {"speaker": "engineer", "role": "工程师", "content": "...", "round": 2, "status": "completed"},
        ...
    ],
}
```

## 流式消费

Team 也支持事件流：

```python
from se_agent import TextDeltaEvent

run = team.run("...")
async for ev in run:
    # 成员 Agent 的所有事件都会冒泡到这里
    if isinstance(ev, TextDeltaEvent):
        print(ev.delta, end="")
result = await run
```

## 完整示例：头脑风暴

```python
import asyncio
from se_agent import SEAgent, AgentConfig, create_team


async def main():
    optimist = SEAgent(AgentConfig(
        name="optimist",
        system_prompt="你是乐观派，总是看到机会",
        model=model,
    ))
    pessimist = SEAgent(AgentConfig(
        name="pessimist",
        system_prompt="你是谨慎派，总是指出风险",
        model=model,
    ))
    synthesizer = SEAgent(AgentConfig(
        name="synthesizer",
        system_prompt="你是综合者，把两方观点融合成结论",
        model=model,
    ))

    team = create_team({
        "name": "brainstorm",
        "members": [
            {"name": "optimist", "role": "乐观派", "agent": optimist},
            {"name": "pessimist", "role": "谨慎派", "agent": pessimist},
            {"name": "synthesizer", "role": "综合者", "agent": synthesizer},
        ],
        "maxRounds": 6,
        "stopWhen": lambda t, r: r >= 3 and t[-1]["speaker"] == "synthesizer",
    })

    result = await team.run("我们应该进军东南亚市场吗？")

    print("=== 会议记录 ===")
    for t in result["transcript"]:
        print(f"[{t['speaker']}] {t['content']}\n")

    print(f"\n=== 最终结论 ===\n{result['output']}")


asyncio.run(main())
```

## 把 Team 作为工具

```python
from se_agent import create_team_tool

team_tool = create_team_tool(team)
# 主 Agent 可以把 team 当作 delegate 工具用
main_agent = SEAgent(AgentConfig(..., tools=[team_tool]))
```

## 与 Org 的区别

| 维度 | Team | Org |
|---|---|---|
| 角色 | 平行成员 | 主管 + 下属 |
| 驱动 | 轮流发言 | 主管主动 @ 委派 |
| 决策 | 共同讨论 | 主管决策 |
| 适用 | 头脑风暴、共创 | 任务分派、汇报 |

下一篇：[17 · Org —— 主管委派](./17-org.md)
