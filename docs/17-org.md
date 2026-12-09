# 17 · Org —— 主管委派

> `create_org` 模拟组织架构：一个主管（manager）+ 多个下属（reports）。主管通过 `@成员名 任务` 的方式点名委派，下属执行后回报。

## 概念

```
Org.run("做一个电商网站")
  ├── 主管轮 1：输出 @backend 设计数据库 schema
  ├── 委派 backend Agent 执行 → 回报
  ├── 主管轮 2：输出 @frontend 设计页面
  ├── 委派 frontend Agent 执行 → 回报
  ├── 主管轮 3：信息够了，直接给最终答复
  └── 完成
```

主管的每轮输出有两种形式：
1. `@成员名 任务描述` → 委派
2. 任何其他文本 → 视为最终答复，run 结束

## 快速上手

```python
from se_agent import SEAgent, AgentConfig, create_org

manager = SEAgent(AgentConfig(
    name="cto",
    system_prompt="你是 CTO，负责技术方案。需要委派时用 @成员名 任务描述 的格式。",
    model=model,
))

backend = SEAgent(AgentConfig(name="backend", system_prompt="你是后端工程师", model=model))
frontend = SEAgent(AgentConfig(name="frontend", system_prompt="你是前端工程师", model=model))

org = create_org({
    "name": "tech-org",
    "manager": manager,
    "reports": [
        {"name": "backend", "role": "后端工程师", "agent": backend},
        {"name": "frontend", "role": "前端工程师", "agent": frontend},
    ],
    "maxDelegations": 5,
    "summarize": True,
})

result = await org.run("设计一个博客系统")
print(result["delegations"])   # 委派记录
print(result["output"])         # 主管最终答复
```

## create_org 选项

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `name` | `str` | — | 组织名 |
| `manager` | `SEAgent` | — | 主管（必填） |
| `reports` | `list[MemberSpec]` | — | 下属列表（至少 1 个，名字唯一） |
| `maxDelegations` | `int` | `3` | 最大委派轮数 |
| `summarize` | `bool` | `True` | 委派后是否回到主管汇总（False 则直接用下属汇报作为最终输出） |

## 委派流程

1. 主管收到输入，其中包含：
   - 用户原始请求
   - 下属名单（名字 + 角色）
   - 已完成的委派与汇报
   - 输出格式约束
2. 主管决策：
   - `@成员名 任务` → 解析出成员 + 任务
   - 其他 → 视为最终答复
3. 委派时，下属 Agent 收到 task 作为 user 输入，独立运行
4. 下属返回后，把汇报追加到 ledger，进入下一轮主管轮

## 委派解析

主管输出 `@backend 设计数据库 schema`：
- 解析**全部** `@成员名` 点名（按出现顺序、同一成员一轮只委派一次）
- 截取各 `@成员名` 之后的文本作为各自任务
- 找不到任何点名 → 视为最终答复

## 并行委派（fan-out / join）

主管一轮输出多个 `@点名` 时，下属**并行执行**（`asyncio.gather`），全部汇报
在同一轮一起回到主管——支持"并行开发 → 都完成后联调 → 并行返工"的标准组织模式：

```
第 1 轮主管：@前端工程师 开发注册页面：…  @后端工程师 实现注册接口：…
            （两人同时开工，汇报一并在第 1 轮回账）
第 2 轮主管：联调发现问题 → @前端工程师 修复 X  @后端工程师 修复 Y（再并行）
第 3 轮主管：联调通过 → 直接输出最终答复
```

配套示例：[examples/22_org_parallel.py](./examples/22_org_parallel.py)（并行委派 + workspace 共享，真实模型）。

## 文件共享（workspace）

org 配置 workspace（`AgentConfig.workspace` 或委派 run 的 `opts.workspace`）后，主管与所有下属在同一空间读写文件：

- org 收到的输入若含多模态文件，自动落入 workspace（消息中替换为文本占位）
- 主管与每次委派的下属 run 共享同一 workspace；下属任务文本自动附上当前可读文件清单
- 下属用 `ws_read` 读取输入、用 `ws_write` 写入产出（需注册 `create_workspace_tools(ws)`）
- 异构环境：成员用 `HttpWorkspace` 指向同一上层 Workspace 服务（`serve_workspace`）

## 返回结构

```python
{
    "run_id": "...",
    "status": "completed",
    "output": "主管最终答复",
    "error": None,
    "steps": 2,
    "usage": None,
    "delegations": [
        {
            "round": 1,
            "assignee": "backend",
            "task": "设计数据库 schema",
            "report": "已设计：用户表、文章表...",
            "status": "completed",
        },
        ...
    ],
}
```

## 完整示例：技术方案设计

```python
import asyncio
from se_agent import SEAgent, AgentConfig, create_org


async def main():
    # 主管
    cto = SEAgent(AgentConfig(
        name="cto",
        system_prompt=(
            "你是 CTO，用户给你需求时，按职责委派下属。"
            "委派格式：@成员名 任务描述（一行）。\n"
            "信息够了就直接输出最终方案。"
        ),
        model=model,
    ))

    # 下属
    backend = SEAgent(AgentConfig(
        name="backend",
        system_prompt="你是后端工程师，负责数据库、API、服务架构",
        model=model,
    ))
    frontend = SEAgent(AgentConfig(
        name="frontend",
        system_prompt="你是前端工程师，负责页面、组件、交互",
        model=model,
    ))
    devops = SEAgent(AgentConfig(
        name="devops",
        system_prompt="你是运维工程师，负责部署、监控、CI/CD",
        model=model,
    ))

    org = create_org({
        "name": "eng-org",
        "manager": cto,
        "reports": [
            {"name": "backend", "role": "后端工程师", "agent": backend},
            {"name": "frontend", "role": "前端工程师", "agent": frontend},
            {"name": "devops", "role": "运维工程师", "agent": devops},
        ],
        "maxDelegations": 5,
    })

    result = await org.run("做一个简单的博客系统")

    print("=== 委派记录 ===")
    for d in result["delegations"]:
        print(f"[轮 {d['round']}] → {d['assignee']}: {d['task']}")
        print(f"  汇报: {d['report'][:100]}...")

    print(f"\n=== 最终方案 ===\n{result['output']}")


asyncio.run(main())
```

## 委派上限保护

`maxDelegations` 防止主管无限委派。达到上限后：
- 强制最后一轮主管必须直接给答复
- 提示："已达到委派上限。请基于已有汇报直接给出最终答复"

## summarize 模式

```python
# org_options 包含 name / manager / reports 等必填配置
# summarize=True（默认）：委派后回到主管，主管汇总输出
org = create_org({**org_options, "summarize": True})

# summarize=False：用最后一个下属的汇报作为最终输出（不再回主管）
org = create_org({**org_options, "summarize": False})
```

## 把 Org 作为工具

```python
from se_agent import create_org_tool

org_tool = create_org_tool(org)
main_agent = SEAgent(AgentConfig(..., tools=[org_tool]))
```

## 与 Team 的选择

| 场景 | 选 Team | 选 Org |
|---|---|---|
| 头脑风暴、平行讨论 | ✅ | ❌ |
| 任务分派、明确职责 | ❌ | ✅ |
| 需要主管决策 | ❌ | ✅ |
| 多视角融合 | ✅ | ❌ |

下一篇：[18 · SuperAgent —— 事件驱动常驻调度](./18-superagent.md)
