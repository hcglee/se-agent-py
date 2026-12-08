"""BackgroundTaskMiddleware（对齐 TS src/middleware/background-task-middleware.ts）：
"要加后台任务就是加一个中间件"——统一放进 config.middleware 显式挂载，AgentConfig 无
后台任务糖。
- 任务表：中间件自持 Agent 级 BackgroundTaskManager（跨 run 存活）；Agent 装配期经
  isinstance 发现本实例，把 manager / threshold_ms 接线进执行器（未挂载 = 能力关闭，
  工具的 background 声明被无视、一律同步执行）
- 工具注入：tools 声明 task_status / task_wait
- 指引注入：每次 run 首次 LLM 调用时把 BACKGROUND_TASK_GUIDE 追加进 system
"""
from __future__ import annotations

from typing import Any, List, Optional

from ..runtime.background_tasks import BackgroundTaskManager
from ..tools.task_tools import BACKGROUND_TASK_GUIDE, create_task_tools
from .inject import append_to_system, once_per_run


class BackgroundTaskMiddleware:
    name = "background-tasks"

    def __init__(self, threshold_ms: Optional[int] = None, manager: Optional[BackgroundTaskManager] = None) -> None:
        # 任务表（Agent 级共享、跨 run 存活）：装配期发现本实例后接线进执行器与 UI 观测入口
        self.manager = manager or BackgroundTaskManager()
        # 后台竞速阈值（毫秒，默认 2000）：background 工具阈值内完成则同步返回，超过才转后台
        self.threshold_ms = threshold_ms if threshold_ms is not None else 2000
        self.tools: List[Any] = create_task_tools(self.manager)
        self._last = {"run_id": None}

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if once_per_run(scope.run.run_id, self._last):
            append_to_system(scope.request, BACKGROUND_TASK_GUIDE)
        await next()
