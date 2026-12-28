"""GoalMiddleware：目标模式（完全独立，不依赖任何其他 middleware）。

- 工具：goal_set（登记目标+验收标准）/ goal_update（推进状态）/ goal_list（查看）
- 注入：每次 LLM 调用追加 [目标模式] 区块（当前目标 + 验收标准 + 完成纪律），幂等
- 状态：实例字段（Agent 级跨 run 存活，进程重启即失——与 TodoMiddleware 同一边界）

分层：goal = 为什么/验收标准（跨 run 锚定）；todo = 怎么干/步骤（run 内执行）。
命名空间互不重叠：本中间件只用 [目标模式] 段落与 goal_* 工具名。

完成判定（业界三层范式，可单独配置、可组合；机制依赖注入，零实例耦合）：
1. 可执行验证 verifier：async (criterion) -> {passed, detail}——goal_update(done) 时逐条机检
   验收标准，任一失败保持 active（可执行的先机检）
2. 独立评审 judge：async (goal, evidence) -> {verdict: pass|revise, reason}——机检通过后交
   独立评审，revise 保持 active（同一模型自评有偏，独立评审拦截"过早宣布完成"）
3. 用户终审 confirm：done 只是"完成候选"，向用户逐条确认后 goal_update(id, confirm=true)
   进入 confirmed 终态（不可变更）——用户是最忠实的 verifier，终审权在人
未配置 verifier/judge 时退化为纯"自证 + 人审"（向后兼容）。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .command_middleware import CommandUsageError
from .inject import append_unique_to_system

GOAL_MARK = "[目标模式]"

_STATUS_MARK = {"active": "[ ]", "done": "[x]", "blocked": "[!]", "replaced": "[-]", "confirmed": "[✓]"}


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


async def _maybe_await(v: Any) -> Any:
    """verifier/judge 允许同步或异步实现。"""
    import inspect

    if inspect.isawaitable(v):
        return await v
    return v


class GoalMiddleware:
    name = "goal"

    def __init__(
        self,
        goals: Optional[List[Dict[str, Any]]] = None,
        verifier: Optional[Any] = None,
        judge: Optional[Any] = None,
    ) -> None:
        """goals：初始目标 [{title, criteria: [str]}]，可选（挂载即用，不依赖命令层）。
        verifier：可执行验证 async (criterion) -> {passed, detail}（同步函数亦可）；
        judge：独立评审 async (goal, evidence) -> {verdict: pass|revise, reason}——
        判定机制由装配层注入，不引用任何 middleware 实例。"""
        self._verifier = verifier
        self._judge = judge
        self._goals: List[Dict[str, Any]] = []
        self._seq = 0
        self._pending: set = set()  # session_id 集合（目标模式开启；目标来自本次任务文本）
        for g in goals or []:
            self._add(str(g.get("title") or ""), [str(c) for c in (g.get("criteria") or [])])

        async def _set(args: Dict[str, Any], ctx: Any = None) -> str:
            title = str(args.get("title") or "").strip()
            criteria = [str(c).strip() for c in (args.get("criteria") or []) if str(c).strip()]
            if not title or not criteria:
                return "目标登记需要 title（标题）与 criteria（至少一条验收标准）"
            gid = self._add(title, criteria)
            run_like = getattr(ctx, "run", None) or ctx  # ctx 可能是 run 本身或含 run 的包装
            sid = getattr(run_like, "session_id", None)
            if sid:
                self._pending.discard(sid)  # 目标已正式登记，撤下"待登记"引导
            return (
                f"目标已登记（{gid}）：{title}\n"
                + "\n".join(f"- {c}" for c in criteria)
                + "\n\n请严格按验收标准推进；未逐条达标不得宣布完成。"
            )

        async def _update(args: Dict[str, Any], ctx: Any = None) -> str:
            gid = str(args.get("id") or "").strip()
            status = str(args.get("status") or "").strip().lower()
            progress = str(args.get("progress") or "").strip()
            goal = next((g for g in self._goals if g["id"] == gid), None)
            if goal is None:
                ids = "、".join(g["id"] for g in self._goals) or "（无）"
                return f"未找到目标 {gid or '(空)'}（现有：{ids}）"
            if goal["status"] == "confirmed":
                return f"目标 {gid} 已确认闭环（终态），不可变更。"
            if args.get("confirm"):  # 第 3 层：用户终审 → 原子终态
                goal["status"] = "confirmed"
                return f"目标 {gid} 已确认闭环 ✅（终态，不可变更）：{goal['title']}"
            if status:
                if status not in ("active", "done", "blocked"):
                    return "status 仅支持 active/done/blocked"
                goal["status"] = status
            if progress:
                goal["progress"] = progress
            if goal["status"] == "done":
                evidence: List[str] = []
                if self._verifier is not None:  # 第 1 层：可执行验证——逐条机检
                    for i, c in enumerate(goal["criteria"], 1):
                        r = await _maybe_await(self._verifier(c))
                        mark = "✅" if r.get("passed") else "❌"
                        evidence.append(f"{mark} 验收标准 {i}「{c}」：{r.get('detail', '')}")
                        if not r.get("passed"):
                            goal["status"] = "active"  # 机检失败：不得进入完成候选
                            return f"目标 {gid} 机器验证未通过（保持 active，请修复后重新声明完成）：\n" + "\n".join(evidence)
                if self._judge is not None:  # 第 2 层：独立评审
                    v = await _maybe_await(self._judge(goal, evidence))
                    verdict = str(v.get("verdict") or "").strip().lower()
                    evidence.append(f"[独立评审 verdict={verdict or 'n/a'}] {v.get('reason', '')}")
                    if verdict != "pass":
                        goal["status"] = "active"
                        return f"目标 {gid} 独立评审建议修订（verdict={verdict or 'n/a'}，保持 active）：\n" + "\n".join(evidence)
                head = "机器验证全部通过" if self._verifier is not None else ("独立评审通过" if self._judge is not None else "完成候选")
                detail = "\n".join(evidence) if evidence else "\n".join(f"- {c}" for c in goal["criteria"])
                return (
                    f"目标 {gid} 已标记完成候选（{head}）。请向用户逐条确认以下验收标准，"
                    f"用户确认后 goal_update(id={gid}, confirm=true) 正式闭环：\n{detail}"
                )
            return f"目标 {gid} 已更新（status={goal['status']}）"

        async def _list(args: Dict[str, Any], ctx: Any = None) -> str:
            return self._render_list() or "当前无目标。可用 goal_set 登记（标题+验收标准）"

        self.tools: List[Any] = [
            _tool(
                "goal_set",
                "登记本次目标：title（目标标题）+ criteria（验收标准列表，逐条可判定）。"
                "同一时刻只有一个活跃目标，新目标会替换旧的。",
                {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "目标标题"},
                        "criteria": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "验收标准列表（逐条可判定是否达成）",
                        },
                    },
                    "required": ["title", "criteria"],
                },
                _set,
            ),
            _tool(
                "goal_update",
                "推进目标状态：active / done（完成候选：自动执行机器验证与独立评审后，需向用户逐条确认）"
                "/ blocked；用户逐条确认验收标准后传 confirm=true 正式闭环（confirmed 终态，不可变更）；可附 progress。",
                {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "目标 id（goal_list 查看）"},
                        "status": {"type": "string", "description": "active / done / blocked"},
                        "confirm": {"type": "boolean", "description": "用户已逐条确认验收标准——true 时目标进入 confirmed 终态（不可变更）"},
                        "progress": {"type": "string", "description": "进度说明，可选"},
                    },
                    "required": ["id"],
                },
                _update,
            ),
            _tool(
                "goal_list",
                "查看当前目标与验收标准",
                {"type": "object", "properties": {}},
                _list,
            ),
        ]

    # ---------- 斜杠命令（自管 /goal） ----------

    @property
    def command_routes(self) -> Dict[str, Dict[str, Any]]:
        return {
            "goal": {
                "description": "进入目标模式：/goal <目标描述>",
                "handler": self._handle_goal_command,
            }
        }

    async def _handle_goal_command(self, args: str, task: str, scope: Any) -> None:
        if args:
            raise CommandUsageError("goal 命令不接收参数（协议 v2：目标来自本次任务文本，命令通道只传命令名）")
        self._pending.add(scope.run.session_id)

    def clear_session(self, session_id: str) -> None:
        self._pending.discard(session_id)

    # ---------- 状态 ----------

    def _add(self, title: str, criteria: List[str]) -> str:
        if not title or not criteria:
            raise ValueError("目标需要 title 与 criteria")
        for g in self._goals:
            if g.get("status") == "active":
                g["status"] = "replaced"  # 同一时刻只有一个活跃目标
        self._seq += 1
        gid = f"g{self._seq}"
        self._goals.append({"id": gid, "title": title, "criteria": criteria, "status": "active", "progress": ""})
        return gid

    # ---------- 注入 ----------

    def _render_list(self) -> str:
        if not self._goals:
            return ""
        lines = []
        for g in self._goals:
            lines.append(f"{_STATUS_MARK.get(g['status'], '[?]')} {g['id']} {g['title']}（{g['status']}）")
            lines.extend(f"    · {c}" for c in g["criteria"])
        return "\n".join(lines)

    def _render_block(self) -> str:
        active = [g for g in self._goals if g["status"] in ("active", "blocked")]
        if not active:
            return (
                f"{GOAL_MARK} 可用 goal_set 登记目标（标题 + 验收标准），goal_update 推进状态，goal_list 查看。"
            )
        lines = [f"{GOAL_MARK} 当前目标："]
        for g in active:
            lines.append(f"- {g['id']} {g['title']}（{g['status']}）")
            lines.extend(f"  · 验收标准：{c}" for c in g["criteria"])
        lines.append(
            "完成纪律：未逐条达标不得宣布完成；达成后 goal_update(id, status=done)——系统会自动执行"
            "机器验证与独立评审（如已配置）；成为完成候选后向用户逐条确认验收标准，"
            "用户确认后 goal_update(id, confirm=true) 正式闭环（终态）。"
        )
        return "\n".join(lines)

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if scope.run.session_id in self._pending:
            append_unique_to_system(
                scope.request,
                "[目标指令] 用户已进入目标模式（目标来自本次任务）。请先调用 goal_set 工具，"
                "针对本次任务登记正式目标（title + criteria 验收标准列表），然后按目标推进任务；"
                "未逐条达标不得宣布完成，达成后 goal_update(status=done) 并向用户逐条确认。",
                marker="[目标指令]",
            )
        append_unique_to_system(scope.request, self._render_block(), marker=GOAL_MARK)
        await next()
