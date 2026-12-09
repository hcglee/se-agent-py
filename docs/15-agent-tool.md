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
    agent: AnyAgent,
    name: str | None = None,
    description: str | None = None,
    max_depth: int = 1,
    background: bool = False,
    persistent: bool = False,
) -> Tool:
    ...
```

## workspace 文件共享

多 Agent 协作的文件透传用 **workspace（共享文件空间）** 解决：主/子 Agent 在同一空间下读写文件。

- **同环境**：主/子 Agent 直接共享同一个 Workspace 实例（`LocalWorkspace` 落同一目录）
- **异构环境**（主/子 Agent 不在同一进程/主机）：通过上层 Workspace 服务
  （`serve_workspace` + `HttpWorkspace`）指向同一端点——抽象后仍是"同一空间"
- 主 Agent 的 workspace **默认共享**给子 Agent（`args.files=false` 关闭）；
  子 Agent 的产出文件经 workspace 快照 diff 以清单回传主 Agent

```python
from se_agent import SEAgent, AgentConfig, create_agent_tool, LocalWorkspace, create_workspace_tools

ws = LocalWorkspace("./team-workspace")          # 共享空间

reviewer = SEAgent(AgentConfig(
    name="reviewer",
    system_prompt="用 ws_read 读取输入文件评审，用 ws_write 写入 output/review.md",
    model=model,
    tools=create_workspace_tools(ws),            # ws_list / ws_read / ws_write
    workspace=ws,                                # 子 Agent 自身也配置同一空间
))
delegate = create_agent_tool(agent=reviewer)     # 委派时自动共享 workspace

lead = SEAgent(AgentConfig(
    name="lead",
    system_prompt="委派评审任务，汇报结论与产出文件",
    model=model,
    tools=[delegate],
    workspace=ws,                                # 主 Agent 配置 workspace
))

# 主 Agent 收到的多模态文件自动落入 workspace（消息中替换为文本占位——纯文本模型也能处理文件）
run = lead.run([
    {"type": "text", "text": "评审需求规格"},
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}},
    {"type": "file", "name": "spec.md", "text": "需求正文…"},
])
```

委派结果形态（主 Agent 只收结论 + 产出文件清单，不收中间过程）：

```
评审结论：…

【产出文件（workspace 共享空间）】
- output/review.md
```

**异构环境**：远端子 Agent 用 `HttpWorkspace` 访问同一空间——

```python
from se_agent import serve_workspace, HttpWorkspace

httpd, url = serve_workspace("./team-workspace")     # 上层 Workspace 服务（守护线程）
remote = HttpWorkspace(url)                          # "另一台机器"上的子 Agent 视角
await remote.write("remote/notice.txt", "...")       # 主侧 LocalWorkspace 直接可见
content = await remote.read("output/review.md")      # 远端读主侧产出
httpd.shutdown()
```

> run 输入中的多模态 parts（data URL / 附件文本）由 runner 自动落入 `input/` 目录并替换为文本占位；
> 外链 URL 尽力下载（失败则占位注明原始 URL，不中断运行）。
> foreign agent 的 `call_fn` 契约中 `opts.workspace` 同样携带共享空间。

## 会话延续（persistent）

`persistent=True` 后，委派时可带 `session` 命名会话：同名会话的协作历史
（每次任务 → 结论 → 产出文件）由工具层保存，下次委派自动注入子 Agent 输入——
**子 Agent 的记忆与主 Agent 完全独立**，主 Agent 只收结论文本与文件引用：

```python
tool = create_agent_tool(agent=developer, persistent=True)

# 第 1 次：开发方案
delegate({"task": "设计缓存模块", "session": "cache"})
# 第 2 次：同名会话自动携带第 1 次的任务与结论
delegate({"task": "按评审意见修订方案", "session": "cache"})
# 不带 session：全新会话，无历史
delegate({"task": "无关新任务"})
```

## 后台执行（background）

`background=True` 时委派**立即返回 ticketId**（不等子 Agent 跑完），主 Agent 可先做别的任务，
之后用同一工具收取结果——适合耗时子任务：

```json
// 第 1 步：提交（立即返回）
{"task": "跑全量回归测试并汇总失败用例"}
// → "子任务已提交后台执行：ticketId=t-a1b2c3…"

// 第 2 步：主 Agent 先干别的，之后收取
{"wait": "t-a1b2c3", "timeout_sec": 600}
// → 子任务结论（未跑完则提示稍后再收取）
```

`create_team_tool` / `create_org_tool` / foreign agent（`create_foreign_agent` 包装后）
都经由本工具委派，以上三项能力同样生效。

## 工具参数

```json
{
  "task": "查找 2024 年 Python 3.13 的新特性，重点关注类型系统改进",
  "session": "research-1",
  "files": true,
  "wait": "t-a1b2c3",
  "timeout_sec": 300
}
```

- `task`：委派任务，必须**自包含**（子 Agent 看不到主 Agent 的对话历史）；收取后台结果时省略，改用 `wait`
- `session`：命名会话 key（persistent 工具）
- `files`：是否把主 Agent 的 workspace 共享给子 Agent（默认 true）——子 Agent 在同一空间读写文件，产出经文件清单回传
- `wait` / `timeout_sec`：后台结果收取（background 工具）

## 执行流程

1. 主 Agent 调用 `delegate_to_researcher`
2. `create_agent_tool` 检查 `ctx.run.depth >= max_depth`，过深则拒绝
3. 启动子 Agent 的独立 run：
   - `session_id = f"{parent_session_id}:sub:{session}"`（persistent 命名会话）
     或 `f"{parent_session_id}:{call_id}"`（缺省：隔离记忆）
   - `parent_run_id = ctx.run.run_id`（链路上下文）
   - `depth = ctx.run.depth + 1`
   - `signal = ctx.signal`（取消传播）
   - `workspace = ctx.run.workspace`（共享文件空间，默认透传）
   - 输入 = 任务文本（+ 延续历史）；文件统一走共享 workspace
4. 等子 Agent 完成，返回结论 + workspace 快照 diff 的产出文件清单作为主 Agent 的 tool result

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
