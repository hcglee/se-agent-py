# 19 · Foreign Agent —— 远程 Agent

> `create_foreign_agent` 把远程部署的 Agent 包装成本地 Agent-like 对象，主 Agent 可以像调用本地 Agent 一样调用它。

## 概念

```
本地 Agent
  └── 调用 delegate_to_remote
        └── Foreign Agent（本地代理对象）
              └── HTTP 调用远程 Agent 服务
                    └── 远程执行返回结果
```

## 快速上手

```python
from se_agent import create_foreign_agent, create_agent_tool, SEAgent, AgentConfig
import httpx


async def call_remote(url: str, input: str, opts: dict | None) -> str:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{url}/run",
            json={"input": input, "opts": opts or {}},
            timeout=60,
        )
        return resp.json()["output"]


# 造远程 Agent 代理
remote = create_foreign_agent(
    name="remote-searcher",
    url="https://agent.example.com/searcher",
    call_fn=call_remote,
)

# 用法 1：直接当本地 Agent 用
result = await remote.run("查找最新论文")
print(result)

# 用法 2：包装成工具给主 Agent
tool = create_agent_tool(agent=remote)
main_agent = SEAgent(AgentConfig(..., tools=[tool]))
```

## create_foreign_agent 签名

```python
def create_foreign_agent(
    *,
    name: str,
    url: str,
    call_fn: Callable[[str, str, Optional[dict]], Any],
    description: str | None = None,
) -> AnyAgent:
    ...
```

参数：
- `name`：本地代理名
- `url`：远程 Agent 端点
- `call_fn`：异步函数 `(url, input, opts) -> str`，实际发起远程调用。
  `opts.workspace` 携带共享文件空间（异构环境：远端用 `HttpWorkspace(url)` 指向同一
  上层 Workspace 服务，与主 Agent 抽象成同一空间）；透传文件时 `input` 可能是
  content parts 列表（业务侧自行序列化，如 JSON.stringify 后 POST）；纯文本任务时 `input` 为 str
- `description`：可选，作为工具描述时使用

## 远程 Agent 服务的契约

远程服务只需暴露一个 HTTP 端点：

```
POST /run
Content-Type: application/json

{
  "input": "用户输入",
  "opts": {"session_id": "...", "depth": 1}
}

Response:
{
  "output": "...",
  "status": "completed"
}
```

服务端可以是另一个 se-agent：

```python
# 服务端：FastAPI 包装
from fastapi import FastAPI
from se_agent import SEAgent, AgentConfig, RunOptions

app = FastAPI()
agent = SEAgent(AgentConfig(...))


@app.post("/run")
async def run_remote(body: dict):
    run = agent.run(body["input"], RunOptions(**body.get("opts", {})))
    result = await run
    return {"output": result.output, "status": result.status}
```

## 完整示例：跨服务调用

```python
import asyncio
import httpx
from se_agent import SEAgent, AgentConfig, RunOptions, create_foreign_agent, create_agent_tool


# 远程调用函数
async def call_remote(url: str, input: str, opts: dict | None = None) -> str:
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            url,
            json={"input": input, "opts": opts or {}},
            headers={"Authorization": "Bearer ..."},
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") == "completed":
            return data["output"]
        return f"远程 Agent 状态: {data.get('status')}"


async def main():
    # 远程专家 Agent
    legal_expert = create_foreign_agent(
        name="legal-expert",
        url="https://agents.example.com/legal/run",
        call_fn=call_remote,
        description="法律专家 Agent，处理合同审查、法律咨询",
    )

    # 本地主编排
    main = SEAgent(AgentConfig(
        name="main",
        system_prompt="你是企业助手，遇到法律问题委派给 legal-expert",
        model=model,
        tools=[create_agent_tool(agent=legal_expert)],
    ))

    run = main.run("帮我审一下这份合同：...")
    result = await run
    print(result.output)


asyncio.run(main())
```

## 错误处理

远程调用失败时 `call_fn` 抛异常，包装的工具会把异常转为字符串：

```python
async def safe_call_remote(url, input, opts):
    try:
        return await call_remote(url, input, opts)
    except httpx.TimeoutException:
        return "远程 Agent 超时"
    except httpx.HTTPStatusError as e:
        return f"远程 Agent 错误: {e.response.status_code}"
    except Exception as e:
        return f"远程调用失败: {e}"
```

## 多 Agent 微服务架构

```
┌─────────────────────────────────────────┐
│  编排 Agent（本地）                      │
│   - 接待用户                            │
│   - 决策路由                            │
└────┬──────────────┬──────────────┬──────┘
     │              │              │
     ▼              ▼              ▼
┌──────────┐  ┌──────────┐  ┌──────────┐
│ 法律 Agent │  │ 财务 Agent │  │ 技术 Agent │
│ (远程)    │  │ (远程)    │  │ (远程)    │
└──────────┘  └──────────┘  └──────────┘
```

每个专家 Agent 独立部署、独立扩缩容。

## 与 create_agent_tool 配合

`create_foreign_agent` 返回的对象符合 `AnyAgent` 协议（有 `name` 和 `run` 方法），所以可直接传给 `create_agent_tool`：

```python
foreign = create_foreign_agent(...)
tool = create_agent_tool(agent=foreign, max_depth=2)
```

## 最佳实践

1. **超时**：远程调用必须设超时（默认 60s+）
2. **重试**：网络问题用 retry，业务错误别重试
3. **认证**：在 `call_fn` 中处理 token / mTLS
4. **监控**：把远程调用纳入 TraceRecorder 或 OpenTelemetry
5. **熔断**：远程故障率高时本地降级

下一篇：[20 · 错误体系](./20-errors.md)
