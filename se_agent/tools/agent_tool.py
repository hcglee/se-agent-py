"""createAgentTool：把子 Agent（AnyAgent）包装成工具——委派即工具调用（对齐 TS src/tools/agent-tool.ts）。

只依赖 AnyAgent 结构化协议（name + run），不依赖 runtime.SEAgent，避免 tools→runtime 反向依赖。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from ..core.types.run import AnyAgent


def create_agent_tool(
    *,
    agent: AnyAgent,
    name: Optional[str] = None,
    description: Optional[str] = None,
    max_depth: int = 1,
) -> Any:
    if name is None:
        clean = re.sub(r"[^a-zA-Z0-9_-]", "_", agent.name)
        name = f"delegate_to_{clean}"
    if description is None:
        description = (
            f"把任务委派给子 Agent「{agent.name}」独立完成。"
            f"传入自包含的任务描述（子 Agent 看不到当前对话），返回子 Agent 的最终回答。"
        )

    async def execute(args: dict, ctx: Any) -> str:
        if ctx.run.depth >= max_depth:
            return (
                f"已达到最大委派深度（{max_depth}），"
                f"请基于已有信息直接回答，或改用其他工具"
            )
        task = str(args.get("task") or "")
        session_id = f"{ctx.run.session_id}:{ctx.call_id}"
        run = agent.run(
            task,
            {
                "session_id": session_id,
                "parent_run_id": ctx.run.run_id,
                "depth": ctx.run.depth + 1,
                "signal": ctx.signal,
            },
        )
        result = await run
        status = getattr(result, "status", "completed")
        if status == "completed":
            return result.output or "(子任务完成但没有输出)"
        if status == "paused":
            return (
                f"子任务已挂起等待外部输入。"
                f"对该子会话执行 resumeRun 即可恢复：session_id={session_id}"
            )
        if status == "cancelled":
            return "子任务被取消"
        err = getattr(result, "error", None)
        return f"子任务失败：{err.message if err else '未知原因'}"

    class _T:
        pass

    t = _T()
    t.name = name
    t.description = description
    t.parameters = {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "委派给子 Agent 的任务描述（自包含：目标、需要的上下文、期望产出）",
            }
        },
        "required": ["task"],
    }
    t.parallel = True
    t.execute = execute
    return t
