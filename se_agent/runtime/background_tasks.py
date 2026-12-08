"""BackgroundTaskManager（对齐 TS src/runtime/background-tasks.ts）。"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Dict, List, Optional


class BackgroundTaskInfo:
    def __init__(self, task_id: str, name: str, status: str, content: Optional[str] = None) -> None:
        self.id = task_id
        self.name = name
        self.status = status  # running | completed | failed | cancelled
        self.content = content


class _Handle:
    def __init__(self, manager: "BackgroundTaskManager", name: str, call_id: str, step: int, ctx: Any, emit: Callable) -> None:
        self.manager = manager
        self.id = f"bg-{call_id}"
        self.name = name
        self.call_id = call_id
        self.step = step
        self.ctx = ctx
        self.emit = emit
        self.signal = asyncio.Event()
        self.signal.reason = None
        manager._tasks[self.id] = {"name": name, "status": "running", "content": None, "started": time.time()}

    def dispose(self) -> None:
        self.manager._tasks.pop(self.id, None)

    def attach(self, promise) -> None:
        async def runner():
            try:
                out = await promise
                content = out if isinstance(out, str) else out.get("content", str(out))
                self.manager._tasks[self.id]["content"] = content
                self.manager._tasks[self.id]["status"] = "completed"
                self.emit({"type": "tool_call_completed", "step": self.step, "result": {
                    "call_id": self.call_id, "name": self.name, "content": content, "state": "success"
                }, "background": True})
            except Exception as e:  # noqa: BLE001
                self.manager._tasks[self.id]["status"] = "failed"
                self.manager._tasks[self.id]["content"] = str(e)
                self.emit({"type": "tool_call_completed", "step": self.step, "result": {
                    "call_id": self.call_id, "name": self.name, "content": f"工具执行出错: {e}", "state": "error"
                }, "background": True})
        asyncio.create_task(runner())


class BackgroundTaskManager:
    def __init__(self) -> None:
        self._tasks: Dict[str, Dict[str, Any]] = {}

    def begin(self, *, name: str, call_id: str, step: int, ctx: Any, emit: Callable) -> _Handle:
        return _Handle(self, name, call_id, step, ctx, emit)

    def list(self) -> List[BackgroundTaskInfo]:
        return [
            BackgroundTaskInfo(tid, t["name"], t["status"], t.get("content"))
            for tid, t in self._tasks.items()
        ]

    async def wait(self, task_id: str, timeout_ms: int) -> Dict[str, Any]:
        end = time.time() + timeout_ms / 1000
        while time.time() < end:
            t = self._tasks.get(task_id)
            if not t:
                return {"status": "cancelled", "content": "任务不存在"}
            if t["status"] in ("completed", "failed", "cancelled"):
                return {"status": t["status"], "content": t.get("content")}
            await asyncio.sleep(0.05)
        t = self._tasks.get(task_id)
        if not t:
            return {"status": "cancelled", "content": "任务不存在"}
        return {"status": t["status"], "content": t.get("content")}

    def status(self, task_id: str) -> Dict[str, Any]:
        t = self._tasks.get(task_id, {})
        return {
            "id": task_id,
            "name": t.get("name", ""),
            "status": t.get("status", "unknown"),
            "content": t.get("content"),
        }

    def cancel(self, task_id: str, reason: Optional[str] = None) -> bool:
        t = self._tasks.get(task_id)
        if not t or t["status"] in ("completed", "failed", "cancelled"):
            return False
        t["status"] = "cancelled"
        t["content"] = f"已取消{': ' + reason if reason else ''}"
        return True
