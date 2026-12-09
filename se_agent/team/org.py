"""createOrg（对齐 TS src/team/org.ts）——简化功能版本。"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any, Callable, List, Optional


def create_org(options: dict) -> Any:
    manager = options.get("manager")
    if not manager or not getattr(manager, "name", None):
        raise ValueError(f"组织 {options.get('name', '')} 需要主管")
    reports = options.get("reports") or []
    if not reports:
        raise ValueError(f"组织 {options['name']} 至少需要一名下属")
    names = set()
    for m in reports:
        if m["name"] in names:
            raise ValueError(f"组织 {options['name']} 成员名重复：{m['name']}")
        names.add(m["name"])
    max_delegations = options.get("maxDelegations", 3)
    summarize = options.get("summarize", True)

    class _OrgLike:
        name = options["name"]

        def run(self, input: str, run_opts: Optional[dict] = None) -> Any:
            run_opts = run_opts or {}
            impl = _OrgRunImpl(options, max_delegations, summarize, input, run_opts)
            return impl

    return _OrgLike()


class _OrgRunImpl:
    def __init__(self, options: dict, max_delegations: int, summarize: bool, input: str, run_opts: dict) -> None:
        self.run_id = uuid.uuid4().hex
        self._options = options
        self._max = max_delegations
        self._summarize = summarize
        self._input = input
        self._run_opts = run_opts
        self._ledger: List[dict] = []
        self._channel = _EventChannel()
        self._cancelled = False
        self._promise = asyncio.create_task(self._execute())

    @property
    def delegations(self) -> List[dict]:
        return list(self._ledger)

    def abort(self, reason: Optional[str] = None) -> None:
        self._cancelled = True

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
        manager = self._options["manager"]
        members = self._options["reports"]
        from ..tools.agent_tool import split_input_files
        from ..workspace import ingest_input_files

        # 输入文件落共享 workspace（主管/下属在同一空间读写）；无 workspace 时仅保留文本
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
        try:
            output = None
            for round in range(1, self._max + 1):
                if self._cancelled:
                    return self._settle("cancelled", None)
                # 主管轮：非最后一轮正常决策（可委派可答复）；最后一轮强制直接答复
                prompt = self._manager_prompt(round == self._max)
                mgr_run = manager.run(prompt, {
                    "session_id": self._run_opts.get("session_id") or f"org:{self.run_id}",
                    "depth": self._run_opts.get("depth", 0),
                    "context": self._run_opts.get("context"),
                    **({"workspace": ws} if ws is not None else {}),
                })
                async for ev in mgr_run:  # 主管事件冒泡到 org 事件流
                    self._channel.push(ev)
                mgr_result = await mgr_run
                if mgr_result.status != "completed":
                    return self._settle("failed", None, getattr(mgr_result, "error", None))
                text = mgr_result.output or ""
                parsed = self._parse_routes(text, members)
                if parsed["kind"] == "answer":
                    output = parsed["text"]
                    break
                # 委派：单成员串行；多成员并行（fan-out），全部汇报齐全后进入下一轮（join）

                async def _dispatch(r: dict, rnd: int) -> tuple:
                    # 下属与主管共享同一 workspace；任务文本附上当前可读文件清单
                    child_task = r["task"]
                    child_opts: dict = {
                        "session_id": f"org:{self.run_id}:d{rnd}-{r['member']['name']}",
                        "depth": self._run_opts.get("depth", 0) + 1,
                        "context": self._run_opts.get("context"),
                    }
                    if ws is not None:
                        child_opts["workspace"] = ws
                        try:
                            files_now = await ws.list()
                        except Exception:  # noqa: BLE001
                            files_now = []
                        if files_now:
                            child_task = (
                                f"{child_task}\n\n【共享 workspace 可读文件（用 ws_read 读取，产出用 ws_write 写入）】\n"
                                + "\n".join(f"- {p}" for p in files_now)
                            )
                    child_run = r["member"]["agent"].run(child_task, child_opts)
                    async for ev in child_run:  # 下属事件冒泡到 org 事件流
                        self._channel.push(ev)
                    return r, await child_run

                results = (
                    [await _dispatch(parsed["routes"][0], round)]
                    if len(parsed["routes"]) == 1
                    else list(await asyncio.gather(*[_dispatch(r, round) for r in parsed["routes"]]))
                )
                if self._cancelled:
                    return self._settle("cancelled", None)
                for r, child_result in results:
                    report = (
                        child_result.output or "(下属未产出内容)"
                        if child_result.status == "completed"
                        else f"(汇报未完成：{child_result.status})"
                    )
                    self._ledger.append({
                        "round": round,
                        "assignee": r["member"]["name"],
                        "task": r["task"],
                        "report": report,
                        "status": child_result.status,
                    })
                if not self._summarize:
                    output = results[0][1].output or "(下属未产出内容)"
                    break
            if output is None:
                # 强制主管答复
                prompt = self._manager_prompt(final=True)
                mgr_run = manager.run(prompt, {
                    "session_id": self._run_opts.get("session_id") or f"org:{self.run_id}",
                    "depth": self._run_opts.get("depth", 0),
                })
                mgr_result = await mgr_run
                output = mgr_result.output or (self._ledger[-1]["report"] if self._ledger else "")
            return self._settle("completed", None, output=output)
        except Exception as e:
            return self._settle("failed", None, e)
        finally:
            self._channel.close()

    def _parse_routes(self, reply: str, members: list) -> dict:
        """解析主管回复中的全部 @点名（按出现顺序）：多成员 = 并行委派（fan-out）。"""
        marks = []
        for m in members:
            start = 0
            while True:
                at = reply.find("@" + m["name"], start)
                if at < 0:
                    break
                marks.append({"index": at, "member": m, "name": m["name"]})
                start = at + len(m["name"]) + 1
        if not marks:
            return {"kind": "answer", "text": reply.strip()}
        marks.sort(key=lambda x: x["index"])
        routes = []
        seen = set()
        for i, mk in enumerate(marks):
            if mk["name"] in seen:  # 同一成员一轮只委派一次
                continue
            seen.add(mk["name"])
            end = marks[i + 1]["index"] if i + 1 < len(marks) else len(reply)
            task = reply[mk["index"] + len(mk["name"]) + 1:end].strip().strip("：:、，,；; ").strip()
            routes.append({"member": mk["member"], "task": task or mk["member"]["role"]})
        return {"kind": "route", "routes": routes}

    def _manager_prompt(self, final: bool = False) -> str:
        roster = "\n".join(f"- {m['name']}（{m['role']}）" for m in self._options["reports"])
        done_text = ""
        if self._ledger:
            done_text = "\n【已完成委派与汇报】\n" + "\n".join(
                f"[第{d['round']}轮] 委派 → {d['assignee']}：{d['task']}\n  汇报：{d['report']}"
                for d in self._ledger
            )
        if final:
            tail = (
                "已达到委派上限。请基于已有汇报直接给出给用户的最终答复（不要再点名委派，不要以 @ 开头）。"
            )
        else:
            tail = (
                "请决定下一步行动，严格按以下格式输出：\n"
                "- 需要委派下属时：@成员名 交办的任务描述（成员名须与名单一字不差）\n"
                "  · 可以一次点名多个下属并行委派：每个 @成员名 后跟各自的任务描述，"
                "他们将同时开工，全部汇报会一并在下方给出（适合前后端并行开发这类 fan-out 场景）；\n"
                "- 信息足够时：直接输出给用户的最终答复（不要以 @ 开头，不要为了委派而委派）。\n"
                "判断规则（必须遵守）：\n"
                "- 只要上面【已完成委派与汇报】为空，且用户请求涉及下属职责内的具体工作，"
                "本轮就必须以 @成员名 开头进行委派——你没有代下属产出具体方案的权限；\n"
                "- 只有当下属的汇报已经出现在【已完成委派与汇报】中，才允许直接输出最终答复。"
            )
        return (
            f"你是组织「{self._options['name']}」的主管，正在处理用户请求。"
            f"下属不是你的工具：由你点名委派，他们独立完成整个任务后向你汇报。\n\n"
            f"【用户请求】\n{self._input}\n\n【你的下属】\n{roster}{done_text}\n\n{tail}"
        )

    def _settle(self, status: str, usage: Any, error: Optional[BaseException] = None, output: Optional[str] = None) -> dict:
        return {
            "run_id": self.run_id,
            "status": status,
            "output": output,
            "error": error,
            "steps": len(self._ledger),
            "usage": usage,
            "delegations": list(self._ledger),
        }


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


def create_org_tool(org: Any, opts: Optional[dict] = None) -> Any:
    from .agent_tool import create_agent_tool
    opts = opts or {}
    if "description" not in opts:
        opts["description"] = (
            f"把任务交给组织「{org.name}」：主管按下属职责点名委派、追问再派并汇总结论。"
        )
    return create_agent_tool(agent=org, **opts)
