# 10 · MCP —— Model Context Protocol 工具包装

> MCP 是 Anthropic 主导的开放协议，让 Agent 连接外部工具/数据源。se-agent 提供 `create_mcp_tools` 把 MCP server 的工具转成 se-agent Tool。

## 概念

```
┌──────────────┐         ┌──────────────┐         ┌──────────────┐
│  SEAgent     │ ──────▶ │  MCP Client  │ ──────▶ │  MCP Server  │
│              │         │  (你的实现)  │         │  (远端工具)  │
└──────────────┘         └──────────────┘         └──────────────┘
```

Python 版采用**骨架实现**：`create_mcp_tools` 接收 MCP server 的工具描述 + 用户提供的 `call_fn`，转成 se-agent Tool 列表。

## 基本用法

```python
from se_agent import create_mcp_tools, SEAgent, AgentConfig

# 假设你有一个 MCP client，能列出工具 + 调用工具
mcp_tools_list = [
    {
        "name": "get_file_contents",
        "description": "读取 GitHub 仓库文件",
        "inputSchema": {
            "type": "object",
            "properties": {
                "owner": {"type": "string"},
                "repo": {"type": "string"},
                "path": {"type": "string"},
            },
            "required": ["owner", "repo", "path"],
        },
    },
]


async def mcp_call(name: str, args: dict) -> str:
    # 调用真实 MCP server
    result = await my_mcp_client.call_tool(name, args)
    return result.content[0].text  # MCP 返回的是 content list


tools = create_mcp_tools(mcp_tools_list, call_fn=mcp_call)

agent = SEAgent(AgentConfig(..., tools=tools))
```

## create_mcp_tools 签名

```python
def create_mcp_tools(
    mcp_tools: list[dict],
    *,
    call_fn: Callable[[str, dict], Any] | None = None,
) -> list[Tool]:
    ...
```

参数：
- `mcp_tools`：MCP server 的 `tools/list` 返回的列表
- `call_fn`：异步函数 `(name, args) -> str`，用于实际调用

## 完整示例：连接 GitHub MCP

```python
import asyncio
from se_agent import SEAgent, AgentConfig, RunOptions, create_mcp_tools


# 假设用官方 mcp 包
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    server_params = StdioServerParameters(
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={"GITHUB_PERSONAL_ACCESS_TOKEN": "ghp_..."},
    )

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 列出工具
            tools_resp = await session.list_tools()
            mcp_tools = [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.inputSchema,
                }
                for t in tools_resp.tools
            ]

            # 包装
            async def call_fn(name, args):
                result = await session.call_tool(name, args)
                return result.content[0].text if result.content else ""

            se_tools = create_mcp_tools(mcp_tools, call_fn=call_fn)

            # 装进 Agent
            agent = SEAgent(AgentConfig(
                name="github-helper",
                system_prompt="你是 GitHub 助手",
                model=model,
                tools=se_tools,
            ))

            run = agent.run("读取 hcglee/se-agent 的 README.md")
            result = await run
            print(result.output)


asyncio.run(main())
```

## 手动实现 MCP call_fn

不想用官方 SDK？用 HTTP 调用也行（如远端 MCP-over-HTTP）：

```python
import httpx


async def mcp_call(name: str, args: dict) -> str:
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"https://my-mcp-server.com/tools/{name}",
            json=args,
            headers={"Authorization": "Bearer ..."},
        )
        return resp.text


tools = create_mcp_tools(mcp_tools_list, call_fn=mcp_call)
```

## 为什么用骨架实现？

MCP 协议本身有 stdio / SSE / HTTP 多种传输，并需要 session 管理、能力协商、工具发现。Python 版采用依赖倒置：

- se-agent 只关心工具契约（name/description/parameters/execute）
- MCP 协议实现交给用户（用 `mcp` 官方包、自己写、或用第三方都行）

这样避免引入重型 MCP 依赖，保持 se-agent 极简。

## 工具示例：常用 MCP Server

| Server | 工具示例 |
|---|---|
| `@modelcontextprotocol/server-filesystem` | read_file, write_file, list_directory |
| `@modelcontextprotocol/server-github` | get_file_contents, create_issue, search_repositories |
| `@modelcontextprotocol/server-postgres` | query, list_tables |
| `@modelcontextprotocol/server-brave-search` | brave_web_search |

## 最佳实践

1. **错误处理**：MCP 调用失败时 `call_fn` 抛出异常，工具会进入 `state=error`，内容会作为工具结果反馈给模型
2. **超时**：MCP 调用设超时，避免卡死
3. **权限**：可在 `call_fn` 内部加审批逻辑（见 06-approval）
4. **缓存**：相同参数的调用可缓存结果

下一篇：[11 · 结构化输出](./11-structured-output.md)
