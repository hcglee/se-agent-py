# 15 · create_agent_tool —— 子 Agent 嵌套

> 把一个 SEAgent 包装成另一个 SEAgent 的工具，实现层级化 Agent 架构。

## 概念

```
主 Agent
  └── 调用工具 delegate_to_researcher
        └── ResearcherAgent（独立 run，自己的工具、记忆、策略）
              └── 返回结果给主 Agent
```

子 Agent 是**独立运行**的：有自己的 max_steps、中间件、记忆空间（独立 session_id）。

## 快速上手

```python
from se_agent import SEAgent, AgentConfig, create_agent_tool

# 子 Agent：专精搜索
researcher = SEAgent(AgentConfig(
    name="researcher",
    system_prompt="你是搜索专家",
    model=model,
    tools=[search_tool],
))

# 包装成工具
research_tool = create_agent_tool(
    agent=researcher,
    name="delegate_to_researcher",   # 默认 delegate_to_<agent.name>
    description="把搜索任务委派给研究员",
    max_depth=2,                     # 最大嵌套深度
)

# 主 Agent
main_agent = SEAgent(AgentConfig(
    name="main",
    system_prompt="你是助手，需要搜索时委派给 researcher",
    model=model,
    tools=[research_tool],
))

# 主 Agent 收到复杂任务时，会调用 delegate_to_researcher({"task": "..."})
```

## create_agent_tool 签名

```python
def create_agent_tool(
    *,
    agent: SEAgent,
    name: str | None = None,
    description: str | None = None,
    max_depth: int = 1,
) -> Tool:
    ...
```

## 工具参数

包装后的工具接收一个 `task` 参数：

```json
{
  "task": "查找 2024 年 Python 3.13 的新特性，重点关注类型系统改进"
}
```

任务描述必须**自包含**（子 Agent 看不到主 Agent 的对话历史）。

## 执行流程

1. 主 Agent 调用 `delegate_to_researcher`
2. `create_agent_tool` 检查 `ctx.run.depth >= max_depth`，过深则拒绝
3. 启动子 Agent 的独立 run：
   - `session_id = f"{parent_session_id}:{call_id}"`（隔离记忆）
   - `parent_run_id = ctx.run.run_id`（链路上下文）
   - `depth = ctx.run.depth + 1`
   - `signal = ctx.signal`（取消传播）
4. 等子 Agent 完成，返回 output 作为主 Agent 的 tool result

## 子 Agent 状态映射

| 子 Agent 状态 | 主 Agent 收到 |
|---|---|
| `completed` | 子 Agent 的 output 文本 |
| `paused` | 提示主 Agent："子任务已挂起，session_id=xxx，可 resumeRun 恢复" |
| `cancelled` | "子任务被取消" |
| `failed` | "子任务失败：原因" |

## 取消传播

父 run 的 abort 会通过 signal 传递给子 run：

```python
run = main_agent.run("长任务")
await asyncio.sleep(1)
run.abort()   # 主 Agent 取消 → 子 Agent 也取消
```

## 完整示例：研究团队

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, create_agent_tool, ToolCallCompletedEvent


async def main():
    # 三个专精子 Agent
    tech_researcher = SEAgent(AgentConfig(
        name="tech", system_prompt="技术研究专家", model=model, tools=[search],
    ))
    market_researcher = SEAgent(AgentConfig(
        name="market", system_prompt="市场分析专家", model=model, tools=[search],
    ))
    writer = SEAgent(AgentConfig(
        name="writer", system_prompt="文档撰写专家", model=model,
    ))

    # 包装成工具
    tools = [
        create_agent_tool(agent=tech_researcher),
        create_agent_tool(agent=market_researcher),
        create_agent_tool(agent=writer),
    ]

    # 主编排 Agent
    editor = SEAgent(AgentConfig(
        name="editor",
        system_prompt=(
            "你是主编，接到写作任务时：\n"
            "1. 委派 tech 和 market 并行调研\n"
            "2. 把结果汇总后委派 writer 撰写\n"
            "3. 输出最终稿件"
        ),
        model=model,
        tools=tools,
        parallel_tool_calls=True,   # 允许并行委派
    ))

    run = editor.run("写一份关于 AI Agent 的行业分析报告")
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent):
            print(f"[委派] {ev.result['name']} 完成")
    result = await run
    print(result.output)


asyncio.run(main())
```

## 多层嵌套

```
editor (depth=0)
  └── delegate_to_writer (depth=1)
        └── writer agent
              └── delegate_to_reviewer (depth=2)
                    └── reviewer agent
```

`max_depth` 防止无限嵌套。

## 与 Team / Org 的区别

| 维度 | create_agent_tool | Team | Org |
|---|---|---|---|
| 调用模型 | 主 Agent 决定何时委派 | 自动多轮发言 | 主管主动点名 |
| 角色 | 单次任务委派 | 多轮讨论 | 层级任务分派 |
| 主 Agent 控制 | 显式 | 隐式（turnPolicy） | 显式（@成员名） |

下一篇：[16 · Team —— 团队会议](./16-team.md)
