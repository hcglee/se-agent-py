"""CommandMiddleware：官方命令层 = 命令协议 + local 内置命令 + 路由器（不含能力命令）。

消息协议 v2（命令与用户 prompt 彻底分离）：
- 命令只来自第二参数通道：run(input, RunOptions(commands=[...]))——输入中的斜杠行识别已废除，
  输入永远原样透传（"/help" 作为任务文本会直接进模型，命令检测是应用层职责）
- 命令表达：字符串只传命令名（"goal" / "help"；容忍前导 "/"）；需要参数用结构化形式
  {"name": "skill", "args": "calc-verify"}——args 即命令参数（如引用的具体技能名）
- 每条命令渲染成独立 user 消息（"[斜杠命令] /xxx ..."）进入消息栈（execute 在 begin 前落栈，
  任务消息之前，模型全程可见、随记忆落盘）——local 命令的执行报告也进消息
- 处理权路由：链上声明 command_routes 的中间件各自处理自己的命令（SkillMiddleware→/skill、
  GoalMiddleware→/goal）；CommandMiddleware 只保留 local 内置 /help /compact /off，
  并通过 clear_session 协议让能力中间件响应 /off
- 零静态耦合：路由基于运行时发现（scope.middlewares + command_routes 约定），无 import 其他中间件
"""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.types.run import AgentRunResult

CMD_MSG_PREFIX = "[斜杠命令]"


class CommandUsageError(Exception):
    """命令参数无效（命令处理器抛出）——API 式命令直接短路返回用法说明，不进 LLM。"""


def _input_text(input: Any) -> Optional[str]:
    """提取输入文本（str 原样；parts 列表拼接 text 部分；无文本返回 None）。"""
    if isinstance(input, str):
        return input
    if isinstance(input, list):
        parts: List[str] = []
        for p in input:
            part = p.model_dump() if hasattr(p, "model_dump") else dict(p)
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text", "")))
        return "\n".join(parts) if parts else None
    return None


def parse_command(text: str) -> Dict[str, str]:
    """解析命令字符串（协议 v2：只接受命令，不含任务文本）。

    "goal" / "/goal" → {name: "goal", args: "", task: ""}；
    "skill calc-verify" → {name: "skill", args: "calc-verify", task: ""}。
    """
    s = str(text).strip().lstrip("/")
    parts = s.split()
    name = parts[0] if parts else ""
    args = s[len(name):].strip() if name else ""
    return {"name": name, "args": args, "task": ""}


def _as_parsed(c: Any) -> Dict[str, str]:
    """规范化命令：字符串 = 命令名（可带命令参数）；dict = {"name", "args", "task"}。"""
    if isinstance(c, str):
        return parse_command(c)
    return {
        "name": str(c.get("name") or "").strip().lstrip("/"),
        "args": str(c.get("args") or "").strip(),
        "task": str(c.get("task") or "").strip(),
    }


def _cmd_text(c: Dict[str, str]) -> str:
    return f"{CMD_MSG_PREFIX} /{c['name']} {c['args']}".rstrip()


class CommandMiddleware:
    name = "commands"

    def __init__(
        self,
        *,
        compactor: Optional[Callable[[str], Awaitable[str]]] = None,
        commands: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """compactor：/compact 的压缩器依赖注入——async (session_id) -> 压缩报告（机制由装配层注入，
        不引用任何 middleware 实例）。commands：用户自定义 local 命令
        {name, description, handler(args, scope)}。能力命令（/skill /goal）由各能力中间件
        通过 command_routes 自声明、自处理，不在这里注册。
        """
        self._compactor = compactor
        self._registry: Dict[str, Dict[str, Any]] = {}
        for c in self._builtin_commands():
            self._registry[c["name"]] = c
        for c in commands or []:
            self.register(c)

    def register(self, command: Dict[str, Any]) -> None:
        name = str(command.get("name") or "").strip().lstrip("/")
        if not name or not re.fullmatch(r"[a-z0-9_-]+", name):
            raise ValueError(f"非法命令名：{name!r}（须匹配 [a-z0-9_-]+）")
        if name in self._registry:
            raise ValueError(f"命令重复注册：/{name}")
        self._registry[name] = {**command, "name": name}

    @property
    def commands(self) -> List[Dict[str, Any]]:
        return list(self._registry.values())

    # ---------- on_run：解析第二参数通道 → 路由 → 命令消息进 loop ----------

    async def on_run(self, scope: Any, next: Any) -> None:
        cmds = [_as_parsed(c) for c in (getattr(scope, "commands", None) or [])]
        if not cmds:
            await next()  # 无命令：输入原样透传（含 "/" 开头文本——命令检测是应用层职责）
            return
        local_results: List[str] = []
        cmd_msgs: List[str] = []
        for c in cmds:
            if not c["name"]:
                scope.result = self._local(scope, self._usage("空命令名", scope))
                return
            entry = self._registry.get(c["name"])
            if entry is not None:  # local：执行并写入命令消息（任务非空时继续 run）
                text = await entry["handler"](c["args"], scope)
                local_results.append(f"/{c['name']}：{text}")
                cmd_msgs.append(f"{_cmd_text(c)}（已执行）：{text}")
                continue
            handler = self._route(scope, c["name"])
            if handler is None:  # API 误用：短路返回用法，任务不执行
                scope.result = self._local(scope, self._usage(f"未知命令：/{c['name']}", scope))
                return
            try:
                await handler(c["args"], c["task"], scope)
            except CommandUsageError as e:
                scope.result = self._local(scope, self._usage(str(e), scope))
                return
            cmd_msgs.append(_cmd_text(c))
        # 纯命令 run（任务输入为空）：短路返回 local 执行结果，不进 LLM
        input_text = _input_text(scope.input)
        if input_text is not None and not input_text.strip():
            scope.result = self._local(scope, "\n\n".join(local_results) or "命令已执行")
            return
        await next({"commandMessages": cmd_msgs})

    # ---------- 路由 ----------

    def _route(self, scope: Any, name: str) -> Optional[Callable[..., Any]]:
        """运行时发现：链上声明 command_routes 的中间件接管对应命令（零静态 import）。"""
        for mw in getattr(scope, "middlewares", None) or []:
            if mw is self:
                continue
            routes = getattr(mw, "command_routes", None)
            if routes and name in routes:
                spec = routes[name]
                return spec["handler"] if isinstance(spec, dict) else spec
        return None

    def _known_routes(self, scope: Any) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for mw in getattr(scope, "middlewares", None) or []:
            if mw is self:
                continue
            routes = getattr(mw, "command_routes", None) or {}
            for name, spec in routes.items():
                out[name] = f"/{name}：{spec.get('description', '') if isinstance(spec, dict) else ''}（{getattr(mw, 'name', '?')} 处理）"
        return out

    # ---------- 内置 local 命令 ----------

    def _builtin_commands(self) -> List[Dict[str, Any]]:
        cmds: List[Dict[str, Any]] = []

        async def _help(args: str, scope: Any) -> str:
            return self._help_text(scope)

        async def _compact(args: str, scope: Any) -> str:
            if self._compactor is None:
                return "未配置压缩器：构造 CommandMiddleware(compactor=...) 后 /compact 才会执行会话压缩"
            return await self._compactor(scope.run.session_id)

        async def _off(args: str, scope: Any) -> str:
            cleared: List[str] = []
            for mw in getattr(scope, "middlewares", None) or []:
                fn = getattr(mw, "clear_session", None)
                if callable(fn):
                    fn(scope.run.session_id)
                    cleared.append(getattr(mw, "name", "?"))
            return f"已退出本会话激活命令（清空：{'、'.join(cleared) or '无'}）"

        cmds.append({"name": "help", "description": "列出可用命令", "kind": "local", "handler": _help})
        cmds.append({"name": "compact", "description": "对当前会话记忆执行一轮就地压缩", "kind": "local", "handler": _compact})
        cmds.append({"name": "off", "description": "退出本会话所有激活命令", "kind": "local", "handler": _off})
        return cmds

    # ---------- 内部 ----------

    def _local(self, scope: Any, text: str) -> AgentRunResult:
        scope.run.emit("command_local", {"session_id": scope.run.session_id, "output": text[:200]})
        return AgentRunResult(run_id=scope.run.run_id, status="completed", steps=0, output=text)

    def _usage(self, msg: str, scope: Any) -> str:
        return f"{msg}\n\n{self._help_text(scope)}"

    def _help_text(self, scope: Any = None) -> str:
        lines = ["可用命令："]
        for c in self._registry.values():
            lines.append(f"- /{c['name']}：{c.get('description', '')}（本地执行）")
        if scope is not None:
            lines.extend(f"- {t}" for t in self._known_routes(scope).values())
        return "\n".join(lines)
