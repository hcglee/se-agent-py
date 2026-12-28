"""命令目录探测：框架层的斜杠命令发现机制（上层应用/前端选择器的数据源）。

三种探测输入，同一固定格式（version + commands）：
- discover_commands([mw1, mw2, ...])——一组中间件实例
- discover_commands(config)——AgentConfig 声明式配置（实例化前即可探测；含 skills 配置糖展开）
- discover_commands(agent)——SEAgent 实例（等价于其装配后的完整中间件链）
- agent.commands property——实例便捷入口

固定格式（JSON-safe，不含 handler，可直接给前端）：
{
  "version": 1,
  "commands": [
    {"name": "goal", "description": "...", "kind": "routed",   # local | routed
     "owner": "goal", "usage": "/goal"},
  ]
}
local = CommandMiddleware 内置/注册的本地命令（本地执行不进模型）；routed = 能力中间件
经 command_routes 约定接口声明的路由命令（声明留在中间件，聚合探测下沉为基础设施）。
重名 → ValueError：装配期暴露冲突，不静默覆盖。commands 按 name 排序（确定性输出）。
"""
from __future__ import annotations

from typing import Any, Dict, List

COMMAND_LIST_VERSION = 1


def _collect(middlewares: List[Any]) -> Dict[str, Any]:
    entries: Dict[str, Dict[str, Any]] = {}

    def _add(name: str, description: str, kind: str, owner: str, usage: str) -> None:
        if name in entries:
            raise ValueError(f"斜杠命令重名：/{name} 同时由 {entries[name]['owner']} 与 {owner} 声明")
        entries[name] = {"name": name, "description": description, "kind": kind, "owner": owner, "usage": usage}

    for mw in middlewares:
        owner = str(getattr(mw, "name", "") or type(mw).__name__)
        if getattr(mw, "name", None) == "commands":  # CommandMiddleware：local 注册表（含用户自定义）
            for c in mw.commands:
                _add(str(c["name"]), str(c.get("description") or ""), "local", owner, f"/{c['name']}")
        routes = getattr(mw, "command_routes", None)  # 能力中间件：command_routes 约定接口
        if routes:
            for name, spec in routes.items():
                s = spec if isinstance(spec, dict) else {}
                _add(str(name), str(s.get("description") or ""), "routed", owner, str(s.get("usage") or f"/{name}"))
    return {"version": COMMAND_LIST_VERSION, "commands": [entries[k] for k in sorted(entries)]}


def discover_commands(source: Any) -> Dict[str, Any]:
    """探测斜杠命令目录。source：中间件列表 / AgentConfig / SEAgent 实例 / 已有目录（幂等透传）。"""
    from .core.types.run import AgentConfig

    if isinstance(source, AgentConfig):
        mws = list(source.middleware or [])
        if getattr(source, "skills", None) and not any(getattr(m, "name", None) == "skills" for m in mws):
            from .middleware.skill_middleware import SkillMiddleware

            mws.insert(0, SkillMiddleware(list(source.skills)))  # 配置糖展开，与装配行为一致
        return _collect(mws)
    if isinstance(source, (list, tuple)):
        return _collect(list(source))
    if isinstance(source, dict) and "commands" in source and "version" in source:
        return source  # 已是目录：幂等透传
    deps = getattr(source, "_deps", None)  # SEAgent 实例：装配后的完整链（含配置糖）
    if isinstance(deps, dict) and "middleware" in deps:
        return _collect(list(deps["middleware"]))
    raise TypeError("discover_commands 需要 中间件列表 / AgentConfig / SEAgent 实例")
