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

### 附录
- [20 · 错误体系](./20-errors.md)
- [22 · 技术内幕（源码讲解）](./22-internals.md)
- [21 · FAQ 与最佳实践](./21-faq.md)
- [examples/](./examples/) —— 全部可运行示例脚本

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
