"""19-foreign-agent 教程配套：远程 Agent——本地 HTTP stub + create_foreign_agent + 委派。

运行：PYTHONPATH=项目根 python3 docs/examples/18_foreign_agent_demo.py
（自包含：stub HTTP 服务随脚本启动/关闭，无外部依赖）
"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import urlopen

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent,
    create_siliconflow_model, create_agent_tool, create_foreign_agent,
)
from _render import StreamRenderer

STUB_PORT = 8791


class _StubHandler(BaseHTTPRequestHandler):
    """远端 Agent stub：/agent?task=... → 固定格式回执（演示远端闭环）。"""

    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        task = (qs.get("task") or [""])[0]
        body = json.dumps({"output": f"REMOTE-STUB-OK 已完成<{task[:60]}>"}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


async def call_fn(url: str, input: str, opts=None) -> str:
    """业务注入的异步调用函数（契约：返回 awaitable）：url + input → 远端输出文本。"""
    sep = "&" if "?" in url else "?"
    target = f"{url}{sep}task={quote(input)}"

    def _call() -> str:
        with urlopen(target, timeout=10) as resp:
            return json.loads(resp.read()).get("output", "")

    return await asyncio.to_thread(_call)


async def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", STUB_PORT), _StubHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # 远端 agent → AnyAgent 协议对象（name + run），可直接进委派树
        remote = create_foreign_agent(
            name="remote",
            url=f"http://127.0.0.1:{STUB_PORT}/agent",
            call_fn=call_fn,
            description="远端翻译服务（stub）",
        )
        assert remote.name == "remote"

        remote_tool = create_agent_tool(
            agent=remote,
            name="delegate_to_remote",
            description="把任务委派给远端 Agent",
        )
        main_agent = SEAgent(AgentConfig(
            name="gateway",
            system_prompt=(
                "你是网关助手。收到任务必须调用 delegate_to_remote 委派给远端完成，"
                "然后把远端返回的原样转述给用户。"
            ),
            model=create_siliconflow_model(),
            tools=[remote_tool],
            middleware=[_ForceTool("delegate_to_remote")],
            max_steps=3,
        ))

        delegated = []
        renderer = StreamRenderer()
        run = main_agent.run("处理任务：hello-remote")
        async for ev in run:
            if isinstance(ev, ToolCallCompletedEvent) and ev.result.get("name") == "delegate_to_remote":
                delegated.append(str(ev.result.get("content", "")))
            renderer.feed(ev)
        renderer.close()
        result = await run

        assert result.status == "completed", result.error
        assert delegated and "REMOTE-STUB-OK" in delegated[0], delegated
        assert "REMOTE-STUB-OK" in result.output, "远端回执应进入最终输出"
        print(f"\n== 远端回执：{delegated[0][:60]}…")
        print("远程 Agent 委派演示通过。")
    finally:
        server.shutdown()


def _ForceTool(tool_name: str):
    """第一步强制模型调用指定工具（保证演示确定性）。"""

    class _MW:
        async def on_llm_call(self, scope, next):
            if scope.run.step == 0:
                scope.request.tool_choice = {
                    "type": "function",
                    "function": {"name": tool_name},
                }
            await next()

    return _MW()


if __name__ == "__main__":
    asyncio.run(main())
