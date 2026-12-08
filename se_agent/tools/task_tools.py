"""后台任务配套工具（对齐 TS src/tools/task-tools.ts）：task_status（查询不等待）/
task_wait（等待并取结果）。SEAgent 挂载 BackgroundTaskMiddleware 后注册 background
工具时自动注入，无需手动注册；同时把 BACKGROUND_TASK_GUIDE 追加到 systemPrompt
（工具用法在提示词与 description 双重说明）。
"""
from __future__ import annotations

from typing import Any, Dict


def _tool(name: str, description: str, parameters: Dict[str, Any], execute: Any) -> Any:
    class _ToolObj:
        pass

    t = _ToolObj()
    t.name = name
    t.description = description
    t.parameters = parameters
    t.parallel = True
    t.execute = execute
    return t


def create_task_tools(manager: Any) -> list:
    async def _status_execute(args: dict, ctx: Any = None) -> str:
        task_id = str(args.get("taskId") or "")
        st = manager.status(task_id)
        if st["status"] == "running":
            return f"任务 {st['id']}（{st['name']}）仍在执行中"
        if st["status"] == "cancelled":
            return f"任务 {st['id']}（{st['name']}）已被取消。{st.get('content') or ''}"
        done = "完成" if st["status"] == "completed" else "失败"
        return f"任务 {st['id']}（{st['name']}）已{done}。结果：{st.get('content') or ''}"

    async def _wait_execute(args: dict, ctx: Any = None) -> str:
        task_id = str(args.get("taskId") or "")
        timeout_sec = float(args.get("timeoutSec") or 120)
        st = await manager.wait(task_id, int(timeout_sec * 1000))
        if st["status"] == "running":
            return "等待超时，任务仍在执行中，可稍后再次 task_wait"
        if st["status"] == "cancelled":
            return f"任务已被取消。{st.get('content') or ''}"
        done = "完成" if st["status"] == "completed" else "失败"
        return f"任务已{done}。结果：{st.get('content') or ''}"

    return [
        _tool(
            "task_status",
            "查询后台任务的状态与结果（不等待，立即返回）",
            {
                "type": "object",
                "properties": {"taskId": {"type": "string", "description": "后台任务 ID（形如 bg-xxx）"}},
                "required": ["taskId"],
            },
            _status_execute,
        ),
        _tool(
            "task_wait",
            "等待后台任务完成并返回其结果；超时则返回当前状态，可再次调用",
            {
                "type": "object",
                "properties": {
                    "taskId": {"type": "string", "description": "后台任务 ID（形如 bg-xxx）"},
                    "timeoutSec": {"type": "number", "description": "最长等待秒数，默认 120"},
                },
                "required": ["taskId"],
            },
            _wait_execute,
        ),
    ]


BACKGROUND_TASK_GUIDE = (
    "\n\n[后台任务] 声明为后台的工具会立即返回 taskId、不阻塞对话。用 task_status(taskId) "
    "查询状态，用 task_wait(taskId, timeoutSec) 等待完成并获取结果；等待超时可再次调用。"
)
