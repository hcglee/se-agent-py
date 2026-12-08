"""SkillMiddleware（对齐 TS src/middleware/skill-middleware.ts）："要加技能就是加一个
中间件"——统一放进 config.middleware 显式挂载，AgentConfig 无技能糖。
- 工具注入：tools 声明 load_skill（Agent 装配期注册进 registry，执行走标准路径、事件齐全）
- 索引注入：每次 run 首次 LLM 调用时把技能索引追加进 system——索引常驻、正文按需
"""
from __future__ import annotations

from typing import Any, List

from ..skills.skill import create_skill_tools, skills_guide
from .inject import append_to_system, once_per_run


class SkillMiddleware:
    name = "skills"

    def __init__(self, skills: list) -> None:
        self._guide = skills_guide(skills)
        self.tools: List[Any] = create_skill_tools(skills)
        self._last = {"run_id": None}

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if once_per_run(scope.run.run_id, self._last):
            append_to_system(scope.request, self._guide)
        await next()
