"""createAgentTool：把子 Agent（AnyAgent）包装成工具——委派即工具调用。

基础契约对齐 TS src/tools/agent-tool.ts，另扩展三项协作能力：
- workspace 共享（文件透传的 workspace 方案）：主 Agent 的 Workspace 默认共享给
  子 Agent（args.files=false 关闭）——主/子 Agent 在同一空间读写文件：同环境共享
  同一 Workspace 实例；异构环境通过上层 Workspace 服务（HttpWorkspace 指向同一
  serve_workspace 端点）抽象成同一空间。子 Agent 的产出文件经 workspace 快照
  diff 回传主 Agent（主 Agent 只收结论 + 产出文件清单）
- 会话延续：persistent=True 时按 args.session 命名会话保存协作历史
  （与主 Agent 上下文相互独立），同名会话再次委派自动携带此前任务与结论
- 后台执行：background=True 时委派立即返回 ticketId（主 Agent 可先做别的任务），
  之后传 {"wait": ticketId} 收取结论
只依赖 AnyAgent 结构化协议（name + run），不依赖 runtime.SEAgent，避免 tools→runtime 反向依赖。
"""
from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from ..core.types.run import AnyAgent


# ---------- 输入拆解（team/org 输入文件落 workspace 前的文本/文件分离） ----------

def split_input_files(input: Any) -> Tuple[str, List[dict]]:
    """把 run 输入拆成 (纯文本, 文件 parts)。str 原样返回；list 中文本合并、其余视为文件。"""
    if input is None:
        return "", []
    if isinstance(input, str):
        return input, []
    if isinstance(input, list):
        texts: List[str] = []
        files: List[dict] = []
        for p in input:
            part = p.model_dump() if hasattr(p, "model_dump") else dict(p)
            if isinstance(part, dict) and part.get("type") == "text":
                texts.append(str(part.get("text", "")))
            else:
                files.append(part)
        return "\n".join(t for t in texts if t), files
    return str(input), []


# ---------- 会话延续：协作历史（与主 Agent 独立） ----------

def _history_text(records: List[dict]) -> str:
    if not records:
        return ""
    lines = ["【此前协作记录（延续会话）】"]
    for i, r in enumerate(records, 1):
        lines.append(f"第{i}次任务：{r['task']}")
        lines.append(f"你的结论：{r['answer']}")
        if r.get("files"):
            lines.append("你产出的文件（workspace）：\n" + "\n".join(f"- {p}" for p in r["files"]))
    return "\n".join(lines)


def _build_sub_input(task: str, history: str) -> str:
    """组装子 run 输入文本（含延续历史）；文件不进消息——统一走共享 workspace。"""
    return task if not history else f"{history}\n\n【本次新任务】\n{task}"


# ---------- workspace 快照 diff：委派期间的产出文件 ----------

async def _ws_snapshot(ws: Any) -> Set[str]:
    try:
        return set(await ws.list())
    except Exception:  # noqa: BLE001
        return set()


# ---------- 工具工厂 ----------

def create_agent_tool(
    *,
    agent: AnyAgent,
    name: Optional[str] = None,
    description: Optional[str] = None,
    max_depth: int = 1,
    background: bool = False,
    persistent: bool = False,
) -> Any:
    if name is None:
        clean = re.sub(r"[^a-zA-Z0-9_-]", "_", agent.name)
        name = f"delegate_to_{clean}"
    base_desc = (
        f"把任务委派给子 Agent「{agent.name}」独立完成，返回其最终结论与产出文件清单。"
        f"主 Agent 的 workspace（共享文件空间）默认共享给子 Agent，双方在同一空间读写文件。"
    )
    if persistent:
        base_desc += " 支持命名会话（args.session）：同名会话自动延续此前协作历史，与主 Agent 上下文相互独立。"
    if background:
        base_desc += " 后台执行：提交后立即返回 ticketId（期间可先做其他任务），之后传 {\"wait\": ticketId} 收取结论。"
    description = description or base_desc

    # persistent：命名会话的协作历史（任务→结论→产出文件）
    _sessions: Dict[str, List[dict]] = {}
    # background：进行中的后台工单
    _tickets: Dict[str, dict] = {}

    def _collect_text(result: Any, session_id: str, produced: List[str]) -> str:
        status = getattr(result, "status", "completed")
        if status == "completed":
            text = getattr(result, "output", None) or "(子任务完成但没有输出)"
            if produced:
                text += "\n\n【产出文件（workspace 共享空间）】\n" + "\n".join(f"- {p}" for p in produced)
            return text
        if status == "paused":
            return (
                f"子任务已挂起等待外部输入。"
                f"对该子会话执行 resumeRun 即可恢复：session_id={session_id}"
            )
        if status == "cancelled":
            return "子任务被取消"
        err = getattr(result, "error", None)
        return f"子任务失败：{err.message if err else '未知原因'}"

    async def _run_and_collect(
        args: dict, ctx: Any, key: str, session_id: str,
        ws: Any, share_files: bool,
    ) -> Tuple[Any, List[str]]:
        task = str(args.get("task") or "")
        history = _history_text(_sessions.get(key, [])) if key else ""
        sub_input = _build_sub_input(task, history)
        sub_opts: Dict[str, Any] = {
            "session_id": session_id,
            "parent_run_id": ctx.run.run_id,
            "depth": ctx.run.depth + 1,
            "signal": ctx.signal,
        }
        # workspace 共享：主/子 Agent 在同一空间读写文件（同环境共享实例；异构走同一服务端点）
        before: Set[str] = set()
        if ws is not None and share_files:
            sub_opts["workspace"] = ws
            before = await _ws_snapshot(ws)
        run = agent.run(sub_input, sub_opts)
        result = await run
        produced: List[str] = []
        if ws is not None and share_files:
            produced = sorted((await _ws_snapshot(ws)) - before)
        status = getattr(result, "status", "completed")
        if key and status == "completed":
            _sessions.setdefault(key, []).append({
                "task": task,
                "answer": getattr(result, "output", None) or "(无输出)",
                "files": produced,
            })
        return result, produced

    async def execute(args: dict, ctx: Any) -> str:
        if ctx.run.depth >= max_depth:
            return (
                f"已达到最大委派深度（{max_depth}），"
                f"请基于已有信息直接回答，或改用其他工具"
            )

        # 收取后台任务结果
        wait_id = str(args.get("wait") or "")
        if wait_id:
            ticket = _tickets.get(wait_id)
            if ticket is None:
                known = "、".join(_tickets) or "（无）"
                return f"未知 ticketId：{wait_id}（已有：{known}）"
            timeout = float(args.get("timeout_sec") or 300)
            try:
                result, produced = await asyncio.wait_for(ticket["task"], timeout=timeout)
            except asyncio.TimeoutError:
                return f"后台任务 {wait_id} 仍在执行（已等待 {timeout:g}s），可稍后再收取"
            except Exception as e:  # noqa: BLE001
                return f"后台任务 {wait_id} 执行失败：{e}"
            return _collect_text(result, ticket["session_id"], produced)

        task = str(args.get("task") or "")
        if not task:
            return "请提供 task（后台收取结果则传 wait=ticketId）"

        # workspace 共享开关（默认共享；files=false 关闭）
        ws = getattr(ctx.run, "workspace", None)
        share_files = args.get("files", True) not in (False, "none", "false", "0")

        # 会话延续：命名会话跨调用复用协作历史（独立于主 Agent）；否则每次委派全新会话
        key = str(args.get("session") or "") if persistent else ""
        session_id = (
            f"{ctx.run.session_id}:sub:{key}" if key
            else f"{ctx.run.session_id}:{ctx.call_id}"
        )

        # 后台执行：立即返回 ticketId，主 Agent 可先做别的
        if background:
            tid = f"t-{uuid.uuid4().hex[:6]}"
            _tickets[tid] = {
                "task": asyncio.create_task(_run_and_collect(args, ctx, key, session_id, ws, share_files)),
                "task_text": task,
                "session_id": session_id,
            }
            return (
                f"子任务已提交后台执行：ticketId={tid}\n"
                f"期间可继续其他工作；完成后调用本工具传 {{\"wait\": \"{tid}\"}} 收取结论。"
            )

        result, produced = await _run_and_collect(args, ctx, key, session_id, ws, share_files)
        return _collect_text(result, session_id, produced)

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
                "description": "委派给子 Agent 的任务描述（自包含：目标、需要的上下文、期望产出）。收取后台结果时省略，改用 wait。",
            },
            "session": {
                "type": "string",
                "description": "命名会话 key：同名会话自动延续此前协作历史（persistent 工具）",
            },
            "files": {
                "type": "boolean",
                "description": "是否把主 Agent 的 workspace 共享给子 Agent（默认 true）——子 Agent 在同一空间读写文件，产出经文件清单回传",
            },
            "wait": {
                "type": "string",
                "description": "收取后台任务结果：传提交时返回的 ticketId（background 工具）",
            },
            "timeout_sec": {
                "type": "number",
                "description": "收取后台结果的等待上限（秒），默认 300",
            },
        },
        "required": [],
    }
    t.parallel = True
    t.execute = execute
    return t
