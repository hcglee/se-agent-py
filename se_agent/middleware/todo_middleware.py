"""TodoMiddleware（对齐 TS src/middleware/todo-middleware.ts）："要加 todo 模式就是加
一个中间件"：
- 工具注入：todo_write（登记/完成）/ todo_list（查看）
- 清单注入：每次 LLM 调用把当前清单动态渲染进 system（模型每步可见，完成后即时更新）
清单存中间件实例字段（Agent 级，跨 run 存活）；进程重启即失——需要持久化时在业务侧
自建清单存储后换用自定义中间件。
"""
from __future__ import annotations

from typing import Any, Dict, List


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


def _render_todos(todos: List[Dict[str, Any]]) -> str:
    if not todos:
        return "\n\n[待办清单] 当前为空。多步任务先用 todo_write 登记，每完成一项立即把 done 置 true。"
    lines = "\n".join(f"{i + 1}. [{'x' if t['done'] else ' '}] {t['content']}" for i, t in enumerate(todos))
    return f"\n\n[待办清单（用 todo_write 维护）]\n{lines}"


class TodoMiddleware:
    name = "todo"

    def __init__(self) -> None:
        self._todos: List[Dict[str, Any]] = []

        async def _write(args: dict, ctx: Any = None) -> str:
            content = str(args.get("content") or "").strip()
            if not content:
                return "待办内容不能为空"
            done = bool(args.get("done"))
            existing = next((t for t in self._todos if t["content"] == content), None)
            if existing:
                existing["done"] = done
            else:
                self._todos.append({"content": content, "done": done})
            pending = sum(1 for t in self._todos if not t["done"])
            mark = " ✅" if done else ""
            return f"待办已更新（共 {len(self._todos)} 项，{pending} 项未完成）：{content}{mark}"

        async def _list(args: dict, ctx: Any = None) -> str:
            return _render_todos(self._todos).strip() if self._todos else "待办清单为空"

        self.tools: List[Any] = [
            _tool(
                "todo_write",
                "登记待办项或更新其完成状态：content 相同视为同一项（存在则更新 done，否则新增）",
                {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "待办内容"},
                        "done": {"type": "boolean", "description": "是否已完成（默认 false）"},
                    },
                    "required": ["content"],
                },
                _write,
            ),
            _tool(
                "todo_list",
                "查看当前待办清单",
                {"type": "object", "properties": {}},
                _list,
            ),
        ]

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        from .inject import append_to_system

        append_to_system(scope.request, _render_todos(self._todos))
        await next()
