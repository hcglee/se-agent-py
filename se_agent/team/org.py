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
                })
                async for ev in mgr_run:  # 主管事件冒泡到 org 事件流
                    self._channel.push(ev)
                mgr_result = await mgr_run
                if mgr_result.status != "completed":
                    return self._settle("failed", None, getattr(mgr_result, "error", None))
                text = mgr_result.output or ""
                parsed = self._parse_route(text, members)
                if parsed["kind"] == "answer":
                    output = parsed["text"]
                    break
                # 委派
                member = parsed["member"]
                delegated_task = parsed["task"]
                child_run = member["agent"].run(delegated_task, {
                    "session_id": f"org:{self.run_id}:d{round}-{member['name']}",
                    "depth": self._run_opts.get("depth", 0) + 1,
                    "context": self._run_opts.get("context"),
                })
                async for ev in child_run:  # 下属事件冒泡到 org 事件流
                    self._channel.push(ev)
                child_result = await child_run
                report = (
                    child_result.output or "(下属未产出内容)"
                    if child_result.status == "completed"
                    else f"(汇报未完成：{child_result.status})"
                )
                self._ledger.append({
                    "round": round,
                    "assignee": member["name"],
                    "task": delegated_task,
                    "report": report,
                    "status": child_result.status,
                })
                if self._cancelled:
                    return self._settle("cancelled", None)
                if not self._summarize:
                    output = report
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

    def _parse_route(self, reply: str, members: list) -> dict:
        best = None
        for m in members:
            at = reply.find("@" + m["name"])
            if at >= 0 and (best is None or at < best["index"]):
                best = {"index": at, "member": m}
        if best is None:
            return {"kind": "answer", "text": reply.strip()}
        task = reply[best["index"] + len(best["member"]["name"]) + 1:].strip()
        return {"kind": "route", "member": best["member"], "task": task or best["member"]["role"]}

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
