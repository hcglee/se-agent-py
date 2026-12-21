#!/usr/bin/env python3
"""MCP 演示 server —— stdio JSON-RPC 传输，零第三方依赖。

完整体现 MCP 三大能力：
- tools       ：可执行操作（get_weather / air_quality）
- resources   ：可读取的上下文数据（使用指南 / 城市档案，URI 寻址）
- prompts     ：可复用的提示词模板（trip_advisor，带参数）

运行：python3 mcp_demo_server.py   （由 MCP client 作为子进程启动）
协议：每行一个 JSON-RPC 2.0 消息（MCP stdio 传输约定：换行分隔，无 LSP 头）
"""
import json
import sys

SERVER_INFO = {"name": "demo-mcp-server", "version": "1.0.0"}
SUPPORTED_VERSIONS = ["2025-06-18", "2024-11-05"]
PROTOCOL_VERSION = SUPPORTED_VERSIONS[0]

# ── tools：可执行操作 ──
WEATHER_DB = {
    "杭州": {"weather": "多云 22°C，东南风 3 级", "aqi": 62},
    "北京": {"weather": "晴 8°C，西北风 4 级", "aqi": 88},
    "上海": {"weather": "小雨 19°C，东风 2 级", "aqi": 55},
}

TOOLS = [
    {
        "name": "get_weather",
        "description": "查询指定城市的当前天气（模拟数据）。仅支持：杭州、北京、上海。",
        "inputSchema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "城市名，如：杭州"}},
            "required": ["city"],
        },
    },
    {
        "name": "air_quality",
        "description": "查询指定城市的空气质量指数 AQI（模拟数据）。",
        "inputSchema": {
            "type": "object",
            "properties": {"city": {"type": "string", "description": "城市名"}},
            "required": ["city"],
        },
    },
]


def _tool_call(name: str, args: dict) -> dict:
    city = str(args.get("city") or "").strip()
    row = WEATHER_DB.get(city)
    if row is None:
        return {"content": [{"type": "text", "text": f"错误：暂无 {city or '（空）'} 的数据（支持：杭州、北京、上海）"}], "isError": True}
    if name == "get_weather":
        return {"content": [{"type": "text", "text": f"{city}：{row['weather']}"}], "isError": False}
    return {"content": [{"type": "text", "text": f"{city} AQI={row['aqi']}（{'良' if row['aqi'] < 100 else '污染'}）"}], "isError": False}


# ── resources：可读取的上下文数据（URI 寻址） ──
RESOURCES = [
    {
        "uri": "demo://weather/guide",
        "name": "天气查询使用指南",
        "description": "约定：回答天气问题前先读本指南；数据为模拟数据，需注明。",
        "mimeType": "text/plain",
    },
    {
        "uri": "demo://city/hangzhou",
        "name": "杭州城市档案",
        "description": "杭州的基本背景信息。",
        "mimeType": "text/plain",
    },
]

RESOURCE_BODIES = {
    "demo://weather/guide": (
        "【天气工具使用约定】\n"
        "1. 先回答用户问的城市，不要编造列表之外的城市。\n"
        "2. 所有天气/AQI 数据来自模拟数据库，回答末尾须注明「（模拟数据）」。\n"
        "3. 如用户同时问天气和空气，分别调用 get_weather 与 air_quality。"
    ),
    "demo://city/hangzhou": (
        "【杭州城市档案】浙江省省会，亚热带季风气候，著名景点西湖、灵隐寺；"
        "科技产业发达（未来科技城、之江实验室）。"
    ),
}


# ── prompts：可复用的提示词模板 ──
PROMPTS = [
    {
        "name": "trip_advisor",
        "description": "生成城市行程建议模板",
        "arguments": [
            {"name": "city", "description": "城市名", "required": True},
            {"name": "days", "description": "旅行天数（默认 1）", "required": False},
        ],
    },
]


def _prompt_get(name: str, args: dict) -> dict:
    city = str(args.get("city") or "").strip() or "杭州"
    days = str(args.get("days") or "1").strip()
    text = (
        f"请为 {city} 规划 {days} 日行程：结合城市档案与实时天气，"
        "给出上午/下午安排与穿衣建议，最后注明（模拟数据）。"
    )
    return {"description": PROMPTS[0]["description"],
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}]}


# ── JSON-RPC 分发 ──
def handle(req: dict) -> dict | None:
    method = req.get("method", "")
    rid = req.get("id")
    params = req.get("params") or {}

    def ok(result: dict) -> dict:
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def err(code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}

    if rid is None:
        return None  # notification（如 notifications/initialized）：不回包

    if method == "initialize":
        wanted = params.get("protocolVersion")
        version = wanted if wanted in SUPPORTED_VERSIONS else PROTOCOL_VERSION
        return ok({
            "protocolVersion": version,
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "serverInfo": SERVER_INFO,
        })
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        return ok(_tool_call(params.get("name", ""), params.get("arguments") or {}))
    if method == "resources/list":
        return ok({"resources": RESOURCES})
    if method == "resources/read":
        uri = params.get("uri", "")
        body = RESOURCE_BODIES.get(uri)
        if body is None:
            return err(-32602, f"未知 resource: {uri}")
        return ok({"contents": [{"uri": uri, "mimeType": "text/plain", "text": body}]})
    if method == "prompts/list":
        return ok({"prompts": PROMPTS})
    if method == "prompts/get":
        return ok(_prompt_get(params.get("name", ""), params.get("arguments") or {}))
    return err(-32601, f"method not supported: {method}")


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
