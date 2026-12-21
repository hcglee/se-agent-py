"""MCP client（stdio JSON-RPC 传输，零第三方依赖）——把真实 MCP server 接进 agent loop。

传输：MCP stdio 约定——子进程 stdin/stdout 每行一个 JSON-RPC 2.0 消息。
生命周期：start() → initialize 握手（拿 serverInfo/capabilities，协议版本协商）
        → notifications/initialized → 按需 request → close()。

三大能力的接入方式：
- tools      ：tools/list → 逐个转 se-agent Tool（inputSchema 直接作 parameters）
- resources  ：不进工具表；桥接工具 mcp_read_resource(uri) 让 agent 按需读取
- prompts    ：不进工具表；桥接工具 mcp_get_prompt(name, arguments) 让 agent 按需取模板
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List, Optional, Tuple

INITIALIZE_TIMEOUT_S = 15.0
REQUEST_TIMEOUT_S = 60.0
CLIENT_INFO = {"name": "se-agent", "version": "1.0.0"}
CLIENT_VERSION = "2025-06-18"


class McpError(Exception):
    """MCP server 返回 JSON-RPC error 或连接失败。"""


class McpClient:
    """一个 MCP server 会话（一个子进程 = 一个 session）。

    用法：
        client = McpClient(["python3", "mcp_demo_server.py"])
        await client.start()
        client.server_info      # {"name": "demo-mcp-server", ...}
        client.capabilities     # {"tools": {}, "resources": {}, "prompts": {}}
        tools = await client.tools_list()
        ...
        await client.close()
    """

    def __init__(self, command: List[str], env: Optional[Dict[str, str]] = None) -> None:
        self.command = command
        self.env = env  # 传给 server 子进程的环境变量（鉴权令牌走这里）
        self.server_info: Dict[str, Any] = {}
        self.capabilities: Dict[str, Any] = {}
        self.protocol_version: Optional[str] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._pending: Dict[int, asyncio.Future] = {}
        self._next_id = 0
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_tail: List[str] = []

    # ---------- 生命周期 ----------

    async def start(self) -> "McpClient":
        self._proc = await asyncio.create_subprocess_exec(
            *self.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self.env,
        )
        self._reader_task = asyncio.ensure_future(self._read_loop())
        # initialize 握手：协议版本协商 + 能力发现（MCP 规定首条请求）
        result = await self._request(
            "initialize",
            {
                "protocolVersion": CLIENT_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
            timeout=INITIALIZE_TIMEOUT_S,
        )
        self.protocol_version = result.get("protocolVersion")
        self.capabilities = result.get("capabilities") or {}
        self.server_info = result.get("serverInfo") or {}
        # initialized 通知（无 id，server 不回包）——握手完成标记
        await self._notify("notifications/initialized", {})
        return self

    async def close(self) -> None:
        if self._proc is not None:
            try:
                self._proc.stdin.close()  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=5)
            except Exception:  # noqa: BLE001
                self._proc.kill()
            self._proc = None
        if self._reader_task is not None:
            self._reader_task.cancel()
            self._reader_task = None

    # ---------- JSON-RPC 底座 ----------

    async def _request(self, method: str, params: dict, timeout: float = REQUEST_TIMEOUT_S) -> Any:
        if self._proc is None or self._proc.stdin is None:
            raise McpError("MCP client 未启动")
        self._next_id += 1
        rid = self._next_id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        self._proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        await self._proc.stdin.drain()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            raise McpError(f"MCP 请求超时（{timeout}s）：{method}") from None
        finally:
            self._pending.pop(rid, None)

    async def _notify(self, method: str, params: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise McpError("MCP client 未启动")
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        self._proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        await self._proc.stdin.drain()

    async def _read_loop(self) -> None:
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        while True:
            line = await proc.stdout.readline()
            if not line:
                break  # EOF：server 退出；pending 请求由 close/timeout 收尾
            try:
                msg = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                continue
            rid = msg.get("id")
            if rid is not None and rid in self._pending:
                fut = self._pending[rid]
                if "error" in msg:
                    e = msg["error"] or {}
                    if not fut.done():
                        fut.set_exception(McpError(f"MCP error {e.get('code')}: {e.get('message')}"))
                elif not fut.done():
                    fut.set_result(msg.get("result"))

    # ---------- 三大能力 ----------

    async def ping(self) -> None:
        await self._request("ping", {})

    async def tools_list(self) -> List[dict]:
        result = await self._request("tools/list", {})
        return list(result.get("tools") or [])

    async def tools_call(self, name: str, arguments: dict) -> str:
        result = await self._request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            text = _content_text(result.get("content"))
            raise McpError(f"MCP 工具 {name} 执行失败：{text}")
        return _content_text(result.get("content"))

    async def resources_list(self) -> List[dict]:
        result = await self._request("resources/list", {})
        return list(result.get("resources") or [])

    async def resources_read(self, uri: str) -> str:
        result = await self._request("resources/read", {"uri": uri})
        return "\n".join(
            c.get("text", "") for c in result.get("contents") or [] if isinstance(c, dict)
        )

    async def prompts_list(self) -> List[dict]:
        result = await self._request("prompts/list", {})
        return list(result.get("prompts") or [])

    async def prompts_get(self, name: str, arguments: Optional[dict] = None) -> str:
        result = await self._request("prompts/get", {"name": name, "arguments": arguments or {}})
        parts = []
        for m in result.get("messages") or []:
            content = m.get("content") or {}
            if content.get("text"):
                parts.append(content["text"])
        return "\n".join(parts)


def _content_text(content: Any) -> str:
    """MCP content 块 → 纯文本（text 块拼接；其他类型降级标注）。"""
    out = []
    for c in content or []:
        if isinstance(c, dict):
            if c.get("type") == "text" or "text" in c:
                out.append(str(c.get("text", "")))
            elif c.get("type") in ("image", "audio"):
                out.append(f"[{c.get('type')} 内容，已省略]")
            elif c.get("type") == "resource":
                out.append(f"[resource: {c.get('uri', '')}]")
    return "\n".join(t for t in out if t)


# ---------- 接进 agent loop ----------


async def connect_mcp(
    command: List[str],
    env: Optional[Dict[str, str]] = None,
    *,
    include_bridge: bool = True,
) -> Tuple[McpClient, List[Any]]:
    """启动 MCP server 会话并返回 (client, se-agent 工具列表)。

    tools 直接进 AgentConfig.tools；resources/prompts 以桥接工具暴露
    （agent 可主动发现与读取）。
    """
    client = McpClient(command, env=env)
    await client.start()
    return client, await create_mcp_session_tools(client, include_bridge=include_bridge)


async def create_mcp_session_tools(client: McpClient, *, include_bridge: bool = True) -> List[Any]:
    """server tools → se-agent Tool；可选挂两个桥接工具（resources / prompts）。"""
    tools: List[Any] = []
    for t in await client.tools_list():
        name = t.get("name") or ""
        description = (t.get("description") or "") + f"（MCP server: {client.server_info.get('name', '?')}）"
        parameters = t.get("inputSchema") or {"type": "object", "properties": {}}

        def make_execute(fn_name: str):  # 闭包安全：默认参数捕获当前 name
            async def execute(args: dict, ctx: Any = None) -> str:
                return await client.tools_call(fn_name, args)
            return execute

        class _T:
            pass

        tool = _T()
        tool.name = name
        tool.description = description
        tool.parameters = parameters
        tool.parallel = True
        tool.execute = make_execute(name)
        tools.append(tool)

    if not include_bridge:
        return tools

    async def read_resource(args: dict, ctx: Any = None) -> str:
        uri = str(args.get("uri") or "").strip()
        if not uri:
            listing = "\n".join(f"- {r['uri']}：{r.get('description', '')}" for r in await client.resources_list())
            return f"可用 resources（用 uri 参数读取）：\n{listing}"
        return await client.resources_read(uri)

    async def get_prompt(args: dict, ctx: Any = None) -> str:
        name = str(args.get("name") or "").strip()
        if not name:
            listing = "\n".join(f"- {p['name']}：{p.get('description', '')}（参数：{[a['name'] for a in p.get('arguments', [])]}）" for p in await client.prompts_list())
            return f"可用 prompts（用 name/arguments 参数获取）：\n{listing}"
        return await client.prompts_get(name, args.get("arguments") or {})

    tools.append(_bridge_tool(
        "mcp_read_resource",
        "读取 MCP server 上的上下文数据（resource）。不带 uri 参数时返回可用清单。",
        {"type": "object", "properties": {"uri": {"type": "string", "description": "resource 的 URI"}},
         "required": []},
        read_resource,
    ))
    tools.append(_bridge_tool(
        "mcp_get_prompt",
        "获取 MCP server 上的提示词模板（prompt）。不带 name 参数时返回可用清单。",
        {"type": "object",
         "properties": {"name": {"type": "string", "description": "prompt 名"},
                         "arguments": {"type": "object", "description": "模板参数"}},
         "required": []},
        get_prompt,
    ))
    return tools


def _bridge_tool(name: str, description: str, parameters: dict, execute) -> Any:
    class _T:
        pass

    t = _T()
    t.name = name
    t.description = description
    t.parameters = parameters
    t.parallel = True
    t.execute = execute
    return t
