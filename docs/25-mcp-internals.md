# 25 · MCP 内幕 —— agent loop 是怎么吃下 MCP 的

> MCP（Model Context Protocol）是 Anthropic 发起的标准：server 以 **tools / resources /
> prompts** 三大能力向外提供上下文与操作。本章讲 se-agent 把一个真实 MCP server
> 接进 agent loop 的完整机制。
> 配套示例：[24_mcp_demo.py](./examples/24_mcp_demo.py) + [mcp_demo_server.py](./examples/mcp_demo_server.py)
> （零第三方依赖的 stdio JSON-RPC 实现，真实模型全链路验证）。

## 连接路径：从 MCP server 到 agent loop 的四步

```
┌─ ① 启动会话 ─────────┐   ┌─ ② 能力发现 ────────┐   ┌─ ③ 注册 ───────────┐   ┌─ ④ 循环内使用 ─────────┐
│ McpClient.start()    │ → │ tools/list          │ → │ ToolRegistry       │ → │ 模型 tool_calls         │
│ 子进程 + initialize  │   │ resources/list      │   │ tools 直接注册      │   │ → tools/call → 回填消息 │
│ 握手（版本协商）      │   │ prompts/list        │   │ resources/prompts  │   │ resources/prompts 走    │
│                      │   │ （capabilities）    │   │ 以桥接工具注册      │   │ 桥接工具按需读取        │
└──────────────────────┘   └─────────────────────┘   └────────────────────┘   └─────────────────────────┘
```

### ① 启动会话（`McpClient.start`）

`connect_mcp(["python3", "mcp_demo_server.py"])` 起一个子进程，然后按 MCP 规定
发**首条请求** `initialize`（带客户端协议版本与 clientInfo）：

```python
client.protocol_version   # "2025-06-18"（协商结果：取双方都支持的最新版）
client.server_info        # {"name": "demo-mcp-server", "version": "1.0.0"}
client.capabilities       # {"tools": {}, "resources": {}, "prompts": {}} —— 能力开关
```

握手完成后再发 `notifications/initialized` 通知（无 id 不回包）。此后所有交互
都是 JSON-RPC 2.0：请求带自增 `id`，client 按行读 stdout、用 `id` 匹配 Future。

### ② 能力发现（三大能力各自的 list）

| 能力 | 发现请求 | 返回 |
| --- | --- | --- |
| tools | `tools/list` | `[{name, description, inputSchema}]` —— inputSchema 是标准 JSON Schema |
| resources | `resources/list` | `[{uri, name, description, mimeType}]` —— URI 寻址的上下文数据 |
| prompts | `prompts/list` | `[{name, description, arguments}]` —— 带参数的提示词模板 |

### ③ 注册（三种东西三种进法）

- **tools → 直接进工具表**：`inputSchema` 直接作为 se-agent 的 `parameters`
  （两者都是 JSON Schema，天然同构，零转换损耗），与本地 `@tool` 工具完全同权
  ——模型在 `build_request` 的 `tools` 数组里看到它们，和内置工具无差别
- **resources / prompts → 不进工具表**，而是以**两个桥接工具**暴露：
  - `mcp_read_resource(uri?)`：带 uri 读内容，不带 uri 返回可用清单（agent 可自主发现）
  - `mcp_get_prompt(name?, arguments?)`：同上，取回模板文本

  为什么桥接而不是直接注入？resources/prompts 是"数据/模板"，数量可能很大且
  使用时机由模型判断——桥接工具把"什么时候读、读哪个"的决定权交给 agent
  本身，避免无关内容挤占上下文。

### ④ agent loop 内的使用（一次调用的完整旅程）

```
用户输入 → strategy.build_request（tools 数组含 MCP 工具的 schema）
        → LLM 返回 tool_calls: [{name: "get_weather", arguments: '{"city":"杭州"}'}]
        → ToolExecutor 执行 tool.execute(args)
        → 桥接层 client.tools_call("get_weather", {"city": "杭州"})
        → MCP 线上：{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"get_weather","arguments":{"city":"杭州"}}}
        → server 返回 {"result":{"content":[{"type":"text","text":"杭州：多云 22°C…"}]}}
        → _content_text 拼纯文本 → 作为工具结果回填 messages（观察）
        → 下一轮 LLM 看到观察 → 继续或收尾
```

`isError: true` 的 tool 结果（业务错误，如查询不存在的城市）→ `McpError` →
executor 包成 `state: "error"` 的工具结果回给模型——模型能看到错误文本并自行纠正。
连接级失败（进程死/超时）→ 异常 → run failed。

## 怎么获取 MCP server 的信息

三个层次，全部在握手后立即可读：

```python
client.server_info        # serverInfo：名字与版本（A2A AgentCard 的对应物）
client.capabilities       # 能力开关：支持 tools/resources/prompts 中的哪些
client.protocol_version   # 协商后的协议版本
await client.tools_list() / resources_list() / prompts_list()   # 详细清单
```

示例 24 的开头就把这些打印出来（serverInfo / capabilities / 工具表）——
任何 MCP server 接入前都可以用这几行"体检"。

## 怎么进行鉴权

MCP 的鉴权发生在**传输层**，协议消息本身不带凭证：

| 传输 | 鉴权方式 | se-agent 接入点 |
| --- | --- | --- |
| **stdio**（当前实现） | 不需要——本地子进程，信任边界是操作系统 | `McpClient(command, env={"API_TOKEN": ...})`：**用 env 把令牌传给 server 子进程**，server 自己校验 |
| **HTTP / SSE**（远程 server） | OAuth 2.1（server 是资源服务器；client 动态注册 + Authorization Code + PKCE）或静态 Bearer token | 预留：`connect_mcp` 增加 `headers` 参数透传 `Authorization`；OAuth 流程建议在业务侧完成、只把 access token 交给 client |

原则（与官方规范一致）：**server 不要收明文密钥参数，也不要把密钥放进工具参数**——
stdio 用环境变量注入，HTTP 用 Authorization 头。示例 server 读的是 stdin 协议消息，
不接触环境变量；真实 server（如需要鉴权的）在启动时读 env 做校验。

## 与既有能力的关系

- `create_mcp_tools(mcp_tools, call_fn=...)`：轻量路径保留——你已经用官方 mcp-sdk
  拿到了 tools 列表时，只做最后一层包装（本轮顺带修了它多工具共用闭包的 bug）
- `connect_mcp`：全托管路径——从启动子进程到注册工具一条龙，demo 即用
- A2A（[24 章](./24-a2a.md)）：MCP 连的是"工具与上下文"，A2A 连的是"agent"；
  一个 agent 可以同时是 MCP server 的消费者和 A2A 网络的节点

## API 速查

| 名称 | 用途 |
| --- | --- |
| `McpClient(command, env)` | stdio MCP 会话（initialize / 三大能力 / ping / close） |
| `connect_mcp(command, env, include_bridge)` | 一条龙：启动 + 发现 + 返回 se-agent 工具表 |
| `create_mcp_session_tools(client)` | server tools → 工具表（含 2 个桥接工具） |
| `create_mcp_tools(tools, call_fn)` | 轻量包装（自有 client / 官方 sdk 场景） |
| `client.tools_call / resources_read / prompts_get` | 三大能力的直接调用 |
| `client.server_info / capabilities / protocol_version` | server 信息 |
