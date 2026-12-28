"""SkillMiddleware（对齐 TS src/middleware/skill-middleware.ts）："要加技能就是加一个
中间件"——统一放进 config.middleware 显式挂载，AgentConfig 无技能糖。
- 工具注入：tools 声明 load_skill（Agent 装配期注册进 registry，执行走标准路径、事件齐全）
- 索引注入：每次 run 首次 LLM 调用时把技能索引追加进 system——索引常驻、正文按需
- 斜杠命令自管：声明 command_routes 接管 /skill——激活的技能正文幂等注入 system
  （session 级存活；/off 经 clear_session 协议清空）
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..skills.skill import create_skill_tools, skills_guide
from .command_middleware import CommandUsageError
from .inject import append_to_system, append_unique_to_system, once_per_run


class SkillMiddleware:
    name = "skills"

    def __init__(self, skills: list) -> None:
        self._skills = list(skills)
        self._guide = skills_guide(skills)
        self.tools: List[Any] = create_skill_tools(skills)
        self._last = {"run_id": None}
        self._active: Dict[str, Dict[str, str]] = {}  # session_id -> {name: 正文}

    # ---------- 斜杠命令（自管 /skill） ----------

    @property
    def command_routes(self) -> Dict[str, Dict[str, Any]]:
        return {
            "skill": {
                "description": "激活技能并在本会话注入其指示：/skill <技能名>",
                "handler": self._handle_skill_command,
            }
        }

    async def _handle_skill_command(self, args: str, task: str, scope: Any) -> None:
        tokens = args.split()
        name = tokens[0] if tokens else ""
        hit = next((s for s in self._skills if s.name == name), None)
        if hit is None:
            avail = "、".join(s.name for s in self._skills) or "（未配置技能）"
            raise CommandUsageError(f"未找到技能「{name}」。可用技能：{avail}")
        body = (getattr(hit, "instructions", "") or "").strip()
        self._active.setdefault(scope.run.session_id, {})[name] = body

    def clear_session(self, session_id: str) -> None:
        self._active.pop(session_id, None)

    # ---------- LLM 注入 ----------

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if once_per_run(scope.run.run_id, self._last):
            append_to_system(scope.request, self._guide)
        for name, body in (self._active.get(scope.run.session_id) or {}).items():
            append_unique_to_system(
                scope.request,
                f"[技能:{name}] 用户激活技能「{name}」，请严格按以下指示执行本会话任务：\n{body}",
                marker=f"[技能:{name}]",
            )
        await next()
