"""createTeam（对齐 TS src/team/team.ts）——简化但功能完整版本。"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Callable, Dict, List, Literal, Optional


async def _pump_agent(run: Any, channel: "_EventChannel") -> None:
    try:
        async for ev in run:
            channel.push(ev)
    except Exception:
        pass


def _add_usage(*usages: Any) -> Any:
    result = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    for u in usages:
        if not u:
            continue
        if isinstance(u, dict):
            result["prompt_tokens"] += int(u.get("prompt_tokens", 0) or 0)
            result["completion_tokens"] += int(u.get("completion_tokens", 0) or 0)
            result["total_tokens"] += int(u.get("total_tokens", 0) or 0)
        else:
            result["prompt_tokens"] += int(getattr(u, "prompt_tokens", 0) or 0)
            result["completion_tokens"] += int(getattr(u, "completion_tokens", 0) or 0)
            result["total_tokens"] += int(getattr(u, "total_tokens", 0) or 0)
    return result if result["total_tokens"] else None


def _serialize_transcript(transcript: List[dict]) -> str:
    if not transcript:
        return "（会议刚开始，尚无发言）"
    return "\n".join(f"[第{t['round']}轮] {t['speaker']}（{t['role']}）：{t['content']}" for t in transcript)


def _member_input(task: str, member: Any, transcript: List[dict]) -> str:
    return (
        f"你是多智能体团队中的成员「{member['name']}」（{member['role']}），正在参加一次团队会议。\n\n"
        f"【团队任务】\n{task}\n\n"
        f"【会议记录】\n{_serialize_transcript(transcript)}\n\n"
        "请以你的角色就任务发言：贡献你的职责范围内的观点、回应其他成员、推动任务前进。"
        "直接输出发言内容，不要复述会议记录，不要输出与发言无关的说明。"
    )


def _member_run_input(member: Any, transcript: List[dict], base_text: str) -> str:
    """成员发言输入：会议文本（含 workspace 文件占位说明）。文件不进消息——统一走共享 workspace。"""
    return _member_input(base_text, member, transcript)


def create_team(options: Dict[str, Any]) -> Any:
    if not options.get("members"):
        raise ValueError(f"团队 {options.get('name', '')} 至少需要一名成员")
    names = set()
    for m in options["members"]:
        if m["name"] in names:
            raise ValueError(f"团队 {options['name']} 成员名重复：{m['name']}")
        names.add(m["name"])
    max_rounds = options.get("maxRounds", 8)
    team_name = options["name"]

    def _run(input: str, run_opts: Optional[dict] = None) -> Any:
        run_opts = run_opts or {}
        impl = _TeamRunImpl(options, max_rounds, input, run_opts)
        return impl

    class _TeamLike:
        name = team_name
        run = staticmethod(_run)

    return _TeamLike()


class _EventChannel:
    def __init__(self) -> None:
        self._queue: asyncio.Queue = asyncio.Queue()
        self._closed = False

    def push(self, ev: Any) -> None:
        if self._closed:
            return
        self._queue.put_nowait(ev)

    def close(self) -> None:
        self._closed = True
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._closed and self._queue.empty():
            raise StopAsyncIteration
        ev = await self._queue.get()
        if ev is None:
            raise StopAsyncIteration
        return ev


class _TeamRunImpl:
    def __init__(self, options: dict, max_rounds: int, input: str, run_opts: dict) -> None:
        self.run_id = uuid.uuid4().hex
        self._options = options
        self._max_rounds = max_rounds
        self._input = input
        self._run_opts = run_opts
        self._ledger: List[dict] = []
        self._channel = _EventChannel()
        self._controller = asyncio.Event()
        self._cancelled = False
        self._finished = False
        self._promise = asyncio.create_task(self._execute())

    @property
    def transcript(self) -> List[dict]:
        return list(self._ledger)

    def abort(self, reason: Optional[str] = None) -> None:
        self._cancelled = True
        self._controller.set()

    def interrupt(self, reason: Optional[str] = None) -> None:
        self.abort(reason)

    def inject(self, content: Any) -> None:
        pass

    def resume(self, id: str, data: Any) -> None:
        pass

    def __await__(self):
        return self._promise.__await__()

    def __aiter__(self):
        return self._channel

    async def _execute(self) -> dict:
        members = self._options["members"]
        from ..tools.agent_tool import split_input_files
        from ..workspace import ingest_input_files

        # 输入文件落共享 workspace（主/成员在同一空间读写）；无 workspace 时仅保留文本
        ws = self._run_opts.get("workspace")
        if not isinstance(self._input, str):
            text_part, file_parts = split_input_files(self._input)
            base_text = text_part
            if ws is not None and file_parts:
                _new_input, stored = await ingest_input_files(self._input, ws)
                if stored:
                    base_text = f"{text_part}\n\n【收到的文件（已存入共享 workspace，可用 ws 工具读取）】\n" + "\n".join(f"- {p}" for p in stored)
        else:
            base_text = self._input
        usage_total = None
        try:
            for round in range(1, self._max_rounds + 1):
                if self._cancelled:
                    return self._settle("cancelled", usage_total)
                # 选人
                speaker = await self._select_speaker(members, round)
                member = next((m for m in members if m["name"] == speaker), None)
                if not member:
                    raise ValueError(f"发言策略返回了未知成员：{speaker}")
                member_run = member["agent"].run(
                    _member_run_input(member, self._ledger, base_text),
                    {
                        "session_id": self._run_opts.get("session_id") or f"team:{self.run_id}:{round}-{member['name']}",
                        "depth": self._run_opts.get("depth", 0) + 1,
                        "context": self._run_opts.get("context"),
                        **({"workspace": ws} if ws is not None else {}),
                    },
                )
                pump = asyncio.create_task(_pump_agent(member_run, self._channel))
                result = await member_run
                await pump
                usage_total = _add_usage(usage_total, getattr(result, "usage", None))
                if self._cancelled:
                    return self._settle("cancelled", usage_total)
                content = (
                    result.output or "(成员未产出内容)"
                    if result.status == "completed"
                    else f"(发言未完成：{result.status})"
                )
                self._ledger.append({
                    "speaker": member["name"],
                    "role": member["role"],
                    "content": content,
                    "round": round,
                    "status": result.status,
                })
                # 终止判定
                stop_when = self._options.get("stopWhen")
                if stop_when:
                    try:
                        if await stop_when(list(self._ledger), round):
                            return self._settle("completed", usage_total)
                    except Exception:
                        pass
            return self._settle("max_steps", usage_total)
        except Exception as e:
            return self._settle("failed", usage_total, e)
        finally:
            self._channel.close()

    async def _select_speaker(self, members: list, round: int) -> str:
        policy = self._options.get("turnPolicy") or {"type": "round_robin"}
        if policy["type"] == "round_robin":
            return members[(round - 1) % len(members)]["name"]
        if policy["type"] == "custom":
            picked = await policy["select"]({
                "task": base_text, "members": members,
                "transcript": self._ledger, "round": round, "signal": self._controller,
            })
            if not any(m["name"] == picked for m in members):
                raise ValueError(f"custom 选人返回了未知成员：{picked}")
            return picked
        # selector: 主持人模型（简化：轮转回退）
        return members[(round - 1) % len(members)]["name"]

    def _settle(self, status: str, usage: Any = None, error: Optional[BaseException] = None) -> dict:
        output = self._ledger[-1]["content"] if self._ledger else ""
        self._finished = True
        return {
            "run_id": self.run_id,
            "status": status,
            "output": output if status in ("completed", "max_steps") else None,
            "error": error,
            "steps": len(self._ledger),
            "usage": usage,
            "transcript": list(self._ledger),
        }


def create_team_tool(team: Any, opts: Optional[dict] = None) -> Any:
    from .agent_tool import create_agent_tool
    opts = opts or {}
    if "description" not in opts:
        opts["description"] = (
            f"把任务交给多智能体团队「{team.name}」协作完成："
            "成员按发言策略多轮讨论，产出团队最终结论。"
        )
    return create_agent_tool(agent=team, **opts)
