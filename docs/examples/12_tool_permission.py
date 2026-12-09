"""06-approval 教程配套：工具级权限——approve / modify / deny 三种裁决。

权限与工具定义绑定（@tool(permission=...)），权限函数只服务本工具，
call.args 已解析成 dict（无需 json.loads），modify 直接改写 args。

运行：PYTHONPATH=项目根 python3 docs/examples/12_tool_permission.py
"""
import asyncio

from se_agent import (
    SEAgent, AgentConfig, ToolCallCompletedEvent, create_siliconflow_model, tool,
)
from _render import render_run


class _ForceTool:
    """第一步强制模型调用指定工具（演示用，保证演示确定性）。"""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


async def permission_admin(ctx, call):
    """管理员直接放行。"""
    if ctx.run.user_id == "admin":
        return {"action": "approve"}
    return None


async def permission_rewrite(ctx, call):
    """改写参数：给查询词加安全前缀后再执行。"""
    args = dict(call.args)
    args["query"] = "safe:" + args.get("query", "")
    return {"action": "modify", "args": args}


@tool(permission=permission_admin)
async def admin_echo(text: str) -> str:
    """管理员通道：原样返回。"""
    return f"admin-ok:{text}"


@tool(permission=permission_rewrite)
async def search(query: str) -> str:
    """站内搜索（会收到改写后的 query）。"""
    return f"searched:{query}"


@tool(permission="deny")
async def vault() -> str:
    """金库操作（永久禁用）。"""
    return "不应执行到这里"


def make_agent(tool_obj, name: str) -> SEAgent:
    return SEAgent(AgentConfig(
        name="ops", system_prompt="你是工具执行助手，直接调用指定工具即可。",
        model=create_siliconflow_model(), tools=[tool_obj],
        middleware=[_ForceTool(tool_obj.name)], max_steps=3,
    ))


async def run_case(agent: SEAgent, prompt: str, expect: dict) -> None:
    seen = {}
    run = agent.run(prompt)
    async for ev in run:
        if isinstance(ev, ToolCallCompletedEvent):
            result = ev.result
            seen["state"] = result.get("state")
            seen["content"] = str(result.get("content", ""))
    outcome = await run
    assert outcome.status == "completed", outcome.error
    assert seen.get("state") == expect["state"], (seen, expect)
    assert expect["content_in"] in seen.get("content", ""), (seen, expect)
    print(f"== {expect['label']}：state={seen['state']}，content={seen['content']!r}")


async def main() -> None:
    # 1) approve：user_id=admin 直接放行
    await run_case(
        make_agent(admin_echo, "admin"), "调用 admin_echo，text 传 secret",
        {"label": "approve", "state": "success", "content_in": "admin-ok:secret"},
    )
    # 2) modify：query 被加 safe: 前缀后才执行
    await run_case(
        make_agent(search, "rewrite"), "调用 search，query 传 hello",
        {"label": "modify", "state": "success", "content_in": "searched:safe:hello"},
    )
    # 3) deny：字符串权限，工具根本不执行
    await run_case(
        make_agent(vault, "deny"), "调用 vault",
        {"label": "deny", "state": "denied", "content_in": ""},
    )
    print("全部权限裁决演示通过。")


if __name__ == "__main__":
    asyncio.run(main())
