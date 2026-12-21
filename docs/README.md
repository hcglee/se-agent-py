# se-agent Python 版 · 完整教程

> se-agent 的 Python 原生实现，对齐 TS 版 [`hcglee/se-agent`](https://github.com/hcglee/se-agent) 的公开 API。
> Python 3.10+，基于 `pydantic` 和 `httpx`，无重型框架依赖。

本教程按模块分章，每章独立可读，含完整可运行示例。

## 章节导航

### 入门
- [00 · 快速开始](./00-quickstart.md) —— 安装、最小示例、运行第一个 Agent

### 基础三件
- [01 · create_model —— 模型接入](./01-model.md) —— OpenAI 兼容协议、SSE 流式、Provider 选项
- [02 · create_tool / @tool —— 工具定义](./02-tool.md) —— **@tool 装饰器自动派生 schema**、create_tool 手写、权限、并行、后台化
- [03 · SEAgent —— Agent 主入口](./03-agent.md) —— AgentConfig / RunOptions / run / 工具注册

### 事件与控制
- [04 · 事件体系（23 类）](./04-events.md) —— 全部事件字段、订阅、消费、自定义事件
- [05 · 主循环控制](./05-control.md) —— abort / interrupt / inject / resume / 挂起
- [06 · 审批（HITL）](./06-approval.md) —— 工具权限决策、human-in-the-loop

### 记忆与扩展
- [07 · Memory](./07-memory.md) —— MemoryMiddleware（一切皆中间件）、压缩端口、KnowledgeMiddleware
- [08 · Middleware](./08-middleware.md) —— RunScope / LLMCallScope / ActingScope 三阶段钩子
- [09 · Skills](./09-skills.md) —— SKILL.md 加载、load_skill 工具
- [10 · MCP](./10-mcp.md) —— Model Context Protocol 工具包装

### 高级
- [11 · 结构化输出](./11-structured-output.md) —— JSON Schema 强约束产出
- [12 · 持久化](./12-persistence.md) —— JsonFileStore、SessionStore 契约
- [13 · 可观测性](./13-observability.md) —— EventBus、ConsoleLogger、TraceRecorder
- [14 · 编排策略](./14-strategy.md) —— ReActStrategy / PlanExecuteStrategy / 自定义策略

### 多 Agent 协作
- [15 · create_agent_tool —— 子 Agent 嵌套](./15-agent-tool.md)
- [16 · Team —— 团队会议](./16-team.md)
- [17 · Org —— 主管委派](./17-org.md)
- [18 · SuperAgent —— 事件驱动常驻调度](./18-superagent.md)
- [19 · Foreign Agent —— 远程 Agent](./19-foreign-agent.md)
- [23 · Workspace —— 多 Agent 共享文件空间](./23-workspace.md)
- [24 · A2A —— 与开放世界 agent 互操作的标准协议](./24-a2a.md)
- [25 · MCP 内幕 —— agent loop 是怎么吃下 MCP 的](./25-mcp-internals.md)

### 附录
- [20 · 错误体系](./20-errors.md)
- [22 · 技术内幕（源码讲解）](./22-internals.md)
- [21 · FAQ 与最佳实践](./21-faq.md)

### 示例索引（`docs/examples/`，全部真实模型可运行）

| 示例 | 配套教程 | 演示内容 |
| --- | --- | --- |
| [00_hello.py](./examples/00_hello.py) | [00 · 快速开始](./00-quickstart.md) | 最小 Agent：一个会调用工具的完整闭环 |
| [01_real_model.py](./examples/01_real_model.py) | [01 · create_model](./01-model.md) | 真实模型流式调用（思考框线 + 正文流式） |
| [02_tool_calling.py](./examples/02_tool_calling.py) | [02 · create_tool / @tool](./02-tool.md) | 工具调用闭环 |
| [10_tool_decorator.py](./examples/10_tool_decorator.py) | [02 · create_tool / @tool](./02-tool.md) | @tool 装饰器自动派生 schema |
| [03_events_stream.py](./examples/03_events_stream.py) | [04 · 事件流](./04-events.md) | isinstance 事件收窄、EventBus、TraceRecorder |
| [11_run_control.py](./examples/11_run_control.py) | [05 · 运行控制](./05-control.md) | vars 变量替换 / inject 插话 / abort 取消 / interrupt 暂停 |
| [12_tool_permission.py](./examples/12_tool_permission.py) | [06 · 审批](./06-approval.md) | approve / modify / deny 三种工具裁决 |
| [04_memory_chat.py](./examples/04_memory_chat.py) | [07 · 记忆](./07-memory.md) | MemoryMiddleware 同 session 记忆与隔离 |
| [05_middleware_retry.py](./examples/05_middleware_retry.py) | [08 · 中间件](./08-middleware.md) | 日志与重试中间件 |
| [13_skills_demo.py](./examples/13_skills_demo.py) | [09 · 技能](./09-skills.md) | load_skill 自动注册、指示注入后严格遵循 |
| [20_mcp_demo.py](./examples/20_mcp_demo.py) | [10 · MCP](./10-mcp.md) | create_mcp_tools 接入 MCP server 工具 |
| [06_structured_output.py](./examples/06_structured_output.py) | [11 · 结构化输出](./11-structured-output.md) | RunOptions.schema + 强制结构化工具 |
| [14_persistence_demo.py](./examples/14_persistence_demo.py) | [12 · 持久化](./12-persistence.md) | JsonFileStore 落盘、ctx.suspend 挂起、resume_run 恢复 |
| [15_observability_demo.py](./examples/15_observability_demo.py) | [13 · 可观测性](./13-observability.md) | EventBus 类订阅、指标收集、Trace 导出 |
| [16_strategy_demo.py](./examples/16_strategy_demo.py) | [14 · 编排策略](./14-strategy.md) | 自定义策略 / PlanExecute / on_max_steps=force_answer |
| [17_agent_tool_demo.py](./examples/17_agent_tool_demo.py) | [15 · 子 Agent](./15-agent-tool.md) | create_agent_tool 委派嵌套 |
| [07_team.py](./examples/07_team.py) | [16 · Team](./16-team.md) | 3 个 Agent 轮流发言 |
| [08_org.py](./examples/08_org.py) | [17 · Org](./17-org.md) | 主管 @委派并汇总（支持多 @ 并行委派 fan-out/join） |
| [09_superagent.py](./examples/09_superagent.py) | [18 · SuperAgent](./18-superagent.md) | trigger → Router → Worker → on_reply |
| [18_foreign_agent_demo.py](./examples/18_foreign_agent_demo.py) | [19 · Foreign Agent](./19-foreign-agent.md) | 本地 HTTP stub + create_foreign_agent + 委派 |
| [19_error_handling_demo.py](./examples/19_error_handling_demo.py) | [20 · 错误体系](./20-errors.md) | 结构化错误摘要 / retryable 启发 / 重试恢复 |
| [21_delegation_collab.py](./examples/21_delegation_collab.py) | [15 · 子 Agent](./15-agent-tool.md) / [23 · Workspace](./23-workspace.md) | 委派协作增强：会话延续 / 后台执行 / workspace 文件共享（含异构环境） |
| [22_org_parallel.py](./examples/22_org_parallel.py) | [17 · Org](./17-org.md) / [23 · Workspace](./23-workspace.md) | org 并行委派（fan-out/join）+ workspace 文件共享 |
| [23_a2a_demo.py](./examples/23_a2a_demo.py) | [24 · A2A](./24-a2a.md) | A2A 双向适配：serve_a2a 暴露 + create_a2a_agent 消费（真实模型全链路） |
| [24_mcp_demo.py](./examples/24_mcp_demo.py) + [mcp_demo_server.py](./examples/mcp_demo_server.py) | [25 · MCP 内幕](./25-mcp-internals.md) | MCP 三大能力接入 agent loop：tools 直连 / resources·prompts 桥接（真实模型） |

运行方式：`PYTHONPATH=项目根 python3 docs/examples/XX_*.py`（需要 `SE_API_KEY` / `SE_MODEL` 环境变量，见 [00 · 快速开始](./00-quickstart.md)）。

## 一图速览

```
create_model()                  @tool                  MemoryMiddleware
     │                              │                          │
     ▼                              ▼                          ▼
┌─────────────────────────────────────────────────────────────────┐
│                        SEAgent(AgentConfig)                     │
│   ReAct/PlanExecute 策略 + Middleware 链 + ToolRegistry         │
└───────────────────────────────┬─────────────────────────────────┘
                                │ run(input, RunOptions)
                                ▼
                          AgentRun (AsyncIterable[SEEvent] + awaitable)
                                │
                                ▼
            ┌───────────────────┴──────────────────┐
            ▼                                      ▼
    async for ev in run                       await run
       (23 类事件流)                            (AgentRunResult)
```

## 版本与依赖

- Python ≥ 3.10（开发用 3.14）
- 必需：`pydantic>=2.0`、`httpx>=0.27`
- 开发：`pytest`、`pytest-asyncio`

安装：

```bash
pip install pydantic httpx
# 或把 se_agent 目录加入 PYTHONPATH
export PYTHONPATH=/workspace:$PYTHONPATH
```
