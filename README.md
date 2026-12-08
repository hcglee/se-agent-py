# se-agent-py

se-agent 的 Python 版——**事件驱动**的 Agent 框架。TS 原版见
[hcglee/se-agent](https://github.com/hcglee/se-agent)，本仓库按 TS 最新提交逐一对齐。

## 特性

- **事件驱动内核**：23 类类型化事件（带 run 内单调 `seq`，支持 `run.from_seq(seq)` 断点重放、
  事件缓冲上限 + 溢出落盘零丢弃），abort 立即取消 / interrupt 优雅暂停 / inject 随时插话
- **一切皆中间件**：记忆、技能、后台任务、待办、知识库、护栏、压缩、重试统一为
  `XxxMiddleware(...)` 构造后放进 `config.middleware` 显式挂载，无配置糖
- **流式止步于 rawCall**：策略与循环只见完整 `LLMResponse`；`@tool` 装饰器自动派生 schema
- **HITL**：工具内 `ctx.suspend()` 任意点挂起，进程内等待或持久化（`resume_run` 跨进程恢复）
- **每步持久化**：`JsonFileStore` 每 run 一文件、原子写、retention 端口；失败不阻断运行
  （`persistence_warning` 事件 + `AgentRunResult.warnings`）
- **多 Agent**：Team（会议）/ Org（主管委派）/ SuperAgent / create_agent_tool 嵌套；A2A 服务零额外依赖
- **协议层零 LLM SDK 依赖**：`httpx` 手写 OpenAI 兼容 + SSE；`create_siliconflow_model()` 环境变量接入

## 安装

```bash
pip install -e .
```

## 30 秒上手

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, TextDeltaEvent, create_siliconflow_model


async def main():
    agent = SEAgent(AgentConfig(
        name="hello",
        system_prompt="你是一句话助手。",
        model=create_siliconflow_model(),   # 读 SILICONFLOW_API_KEY / SILICONFLOW_MODEL 环境变量
    ))

    run = agent.run("用一句话介绍你自己", RunOptions(session_id="demo"))
    async for ev in run:
        if isinstance(ev, TextDeltaEvent):
            print(ev.delta, end="", flush=True)
    result = await run
    print(f"\n[{result.status}]")


asyncio.run(main())
```

## 文档

完整教程在 [docs/](./docs/README.md)：00-quickstart · 01-model · 02-tool · 03-agent ·
04-events · 05-control · 06-approval · 07-memory · 08-middleware · 09-skills · 10-mcp ·
11-structured-output · 12-persistence · 13-observability · 14-strategy · 15-agent-tool ·
16-team · 17-org · 18-superagent · 19-a2a · 20-errors · 21-faq。

可运行示例：[docs/examples/](./docs/examples/)（真实模型驱动，无模拟响应）。

## 测试

```bash
export SILICONFLOW_API_KEY=...   # 模型相关用例走真实 API
export SILICONFLOW_MODEL=...
PYTHONPATH=. python3 -m pytest tests/ -q
```

MIT License
