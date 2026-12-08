"""createSuperAgent（对齐 TS src/superagent/superagent.ts）——简化功能版本。"""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Dict, List, Optional


def create_super_agent(options: dict) -> Any:
    router = options.get("router")
    worker = options.get("worker")
    if not router or not getattr(router, "name", None):
        raise ValueError("Super-agent 需要 router（常驻研判会话）")
    if not worker or not getattr(worker, "name", None):
        raise ValueError("Super-agent 需要 worker（执行体）")

    return _SuperAgentImpl(options)


class _SuperAgentImpl:
    def __init__(self, options: dict) -> None:
        self.name = options.get("name", "super-agent")
        self.run_id = uuid.uuid4().hex
        self._router = options["router"]
        self._worker = options["worker"]
        self._policy = options.get("policy", {})
        self._on_reply = options.get("onReply")
        self._to_report = options.get("toReport") or self._derive_report
        self._max_concurrent = options.get("maxConcurrent", 4)
        self._threads: Dict[str, dict] = {}
        self._ticket_map: Dict[str, dict] = {}
        self._eval_log: List[dict] = []
        self._replies: List[dict] = []
        self._live_runs: Dict[str, Any] = {}
        self._dispatch_queue: List[dict] = []
        self._delivering: set = set()
        self._seen: set = set()
        self._busy = 0
        self._active_workers = 0
        self._ticket_seq = 0
        self._eval_seq = 0
        self._closed = False
        self._ctrl = asyncio.Event()
        self._channel = _EventChannel()

    # ---------- Submit ----------

    def submit(self, trigger: dict) -> dict:
        if self._closed:
            raise ValueError(f"Super-agent「{self.name}」已关闭")
        tid = trigger.get("id") or f"trg-{uuid.uuid4().hex[:8]}"
        if tid in self._seen:
            return {"trigger_id": tid, "status": "duplicate"}
        self._seen.add(tid)
        full = {**trigger, "id": tid, "ts": trigger.get("ts") or time.time()}
        th = self._thread_of(full.get("threadKey", "default"))
        th.setdefault("triggers", []).append(full)
        th.setdefault("queue", []).append(full)

        # gate
        gate_fn = self._policy.get("gate")
        if gate_fn:
            try:
                gate_result = gate_fn(full)
            except Exception:
                gate_result = True
        else:
            gate_result = True
        if gate_result is False:
            return {"trigger_id": tid, "status": "filtered", "disposition": "filtered"}
        strength = "explicit" if gate_result is True else gate_result

        # 直通
        open_tickets = [k for k in self._ticket_map.values() if k["status"] == "running" and full.get("threadKey") in k.get("subscriptions", [])]
        if open_tickets:
            for k in open_tickets:
                run = self._live_runs.get(k["id"])
                if run:
                    try:
                        run.inject(self._format_trigger(full))
                    except Exception:
                        k.setdefault("inputs", []).append(self._format_trigger(full))
                else:
                    k.setdefault("inputs", []).append(self._format_trigger(full))
            return {"trigger_id": tid, "status": "accepted", "disposition": "fanned-out"}

        # 复活
        if strength == "explicit":
            ended = sorted(
                [k for k in self._ticket_map.values() if k["status"] == "ended" and k.get("endReason") != "stopped" and full.get("threadKey") in k.get("subscriptions", [])],
                key=lambda k: -k.get("createdAt", 0),
            )
            if ended:
                ticket = ended[0]
                ticket["status"] = "running"
                ticket.pop("endedAt", None)
                ticket.pop("endReason", None)
                ticket.setdefault("inputs", []).append(self._format_trigger(full))
                self._dispatch_ticket(ticket)
                return {"trigger_id": tid, "status": "accepted", "disposition": "resumed"}

        # 研判
        asyncio.create_task(self._eval_loop(th))
        return {"trigger_id": tid, "status": "accepted", "disposition": "eval-queued"}

    def stop(self, ticket_id: str, reason: Optional[str] = None) -> None:
        ticket = self._ticket_map.get(ticket_id)
        if not ticket or ticket["status"] != "running":
            return
        ticket["status"] = "ended"
        ticket["endedAt"] = time.time()
        ticket["endReason"] = "stopped"
        run = self._live_runs.get(ticket_id)
        if run:
            try:
                run.abort(reason or "人员叫停")
            except Exception:
                pass

    # ---------- 查询 ----------

    @property
    def events(self):
        return self._channel

    def tickets(self) -> List[dict]:
        return sorted(
            [{k: v for k, v in t.items()} for t in self._ticket_map.values()],
            key=lambda t: t.get("createdAt", 0),
        )

    def evals(self) -> List[dict]:
        return [dict(r) for r in self._eval_log]

    def replies(self) -> List[dict]:
        return [dict(r) for r in self._replies]

    def usage(self) -> Optional[dict]:
        total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        for t in self._live_runs.values():
            pass  # 简化版本：不累计 worker 用量
        # 简化：未真实累计用量
        return None

    async def wait_idle(self) -> None:
        # 先让已创建的 eval/worker task 获得首次调度（否则 _busy 尚未递增，会误判空闲）
        await asyncio.sleep(0)
        while self._busy > 0 and not self._closed:
            await asyncio.sleep(0.1)

    async def close(self, reason: Optional[str] = None) -> None:
        if self._closed:
            return
        self._closed = True
        self._ctrl.set()
        for run in list(self._live_runs.values()):
            try:
                run.abort(reason or "closed")
            except Exception:
                pass
        await self.wait_idle()
        self._channel.close()

    # ---------- 内部 ----------

    def _thread_of(self, key: str) -> dict:
        th = self._threads.get(key)
        if not th:
            th = {"key": key, "triggers": [], "queue": [], "eval_running": False}
            self._threads[key] = th
        return th

    async def _eval_loop(self, th: dict) -> None:
        if th["eval_running"]:
            return
        th["eval_running"] = True
        self._busy += 1
        try:
            while th["queue"] and not self._ctrl.is_set():
                batch = th["queue"][:]
                th["queue"].clear()
                decision = await self._assess(th, batch)
                self._eval_seq += 1
                self._eval_log.append({
                    "id": f"e-{self._eval_seq}",
                    "threadKey": th["key"],
                    "triggerIds": [t["id"] for t in batch],
                    "decision": decision,
                    "ts": time.time(),
                })
                if decision.get("kind") == "accept":
                    await self._accept(th, batch, decision)
        finally:
            th["eval_running"] = False
            self._busy -= 1

    async def _assess(self, th: dict, batch: list) -> dict:
        input = self._format_assessment_input(th, batch)
        try:
            run = self._router.run(input, {"session_id": f"{self.name}:router", "depth": 0})
            result = await run
            if getattr(result, "status", None) == "completed":
                text = result.output or ""
                # 简化解析：如果包含 "@" + 非空 → 视为 accept
                if batch and text.strip() and not text.strip().startswith("ignore"):
                    return {"kind": "accept", "task": text.strip()}
        except Exception:
            pass
        return {"kind": "ignore", "reason": "研判简化降级"}

    async def _accept(self, th: dict, batch: list, decision: dict) -> None:
        primary = batch[0]
        self._ticket_seq += 1
        ticket = {
            "id": f"t-{self._ticket_seq}",
            "threadKey": th["key"],
            "task": decision.get("task", primary.get("text", "")),
            "mandate": {"policyVersion": self._policy.get("version", "v0"), "actor": primary.get("actor")},
            "status": "running",
            "createdAt": time.time(),
            "subscriptions": [th["key"]],
            "reports": [],
            "inputs": [],
        }
        self._ticket_map[ticket["id"]] = ticket
        await self._reply({"kind": "ack", "threadKey": th["key"], "ticketId": ticket["id"], "text": f"已受理 #{ticket['id']}：{ticket['task'][:80]}"})
        self._dispatch_ticket(ticket)

    def _dispatch_ticket(self, ticket: dict) -> None:
        if self._closed or self._ctrl.is_set():
            self._finish_ticket(ticket, "closed")
            return
        if ticket["id"] in self._delivering:
            return
        self._delivering.add(ticket["id"])
        self._busy += 1
        if self._active_workers >= self._max_concurrent:
            self._dispatch_queue.append(ticket)
            return
        asyncio.create_task(self._start_worker(ticket))

    async def _start_worker(self, ticket: dict) -> None:
        self._active_workers += 1
        self._delivering.discard(ticket["id"])
        try:
            inputs = list(ticket.get("inputs", []))
            ticket["inputs"] = []
            input = (
                f"原始任务：{ticket['task']}\n\n" + "\n".join(inputs) + "\n\n请结合以上线程新消息继续该任务。"
                if inputs else ticket["task"]
            )
            run = self._worker.run(input, {
                "session_id": f"ticket:{ticket['id']}",
                "depth": 1,
            })
            self._live_runs[ticket["id"]] = run
            try:
                async for ev in run:
                    self._channel.push(ev)
            except Exception:
                pass
            result = await run
            report = self._to_report(result)
            ticket.setdefault("reports", []).append(report)
            await self._on_report(ticket, report)
        finally:
            self._active_workers -= 1
            self._live_runs.pop(ticket["id"], None)
            self._busy -= 1
            # 派发下一个
            if self._dispatch_queue:
                next_t = self._dispatch_queue.pop(0)
                self._dispatch_ticket(next_t)
            if self._busy == 0:
                # 通知 wait_idle 的等待者
                pass

    async def _on_report(self, ticket: dict, report: dict) -> None:
        status = report.get("status", "progress")
        if status in ("ready", "completed"):
            await self._reply({"kind": "result", "threadKey": ticket["threadKey"], "ticketId": ticket["id"], "text": report.get("summary", "")})
            self._finish_ticket(ticket, "completed")
        elif status == "dropped":
            await self._reply({"kind": "note", "threadKey": ticket["threadKey"], "ticketId": ticket["id"], "text": f"#{ticket['id']} 无需处理：{report.get('summary', '')}"})
            self._finish_ticket(ticket, "dropped")
        elif status == "blocked":
            await self._reply({"kind": "question", "threadKey": ticket["threadKey"], "ticketId": ticket["id"], "text": report.get("question") or report.get("summary", "")})
        elif status == "failed":
            await self._reply({"kind": "note", "threadKey": ticket["threadKey"], "ticketId": ticket["id"], "text": f"#{ticket['id']} 执行失败：{report.get('summary', '')}"})
            self._finish_ticket(ticket, "failed")

    def _finish_ticket(self, ticket: dict, reason: str) -> None:
        ticket["status"] = "ended"
        ticket["endedAt"] = time.time()
        ticket["endReason"] = reason

    async def _reply(self, reply: dict) -> None:
        self._replies.append(reply)
        if self._on_reply:
            try:
                await self._on_reply(reply)
            except Exception as e:
                self._channel.push({"type": "custom", "name": "super_reply_failed", "payload": {"reply": reply, "error": str(e)}})

    def _derive_report(self, result: Any) -> dict:
        status = getattr(result, "status", None)
        if status == "completed":
            return {"status": "ready", "summary": result.output or "(完成但无输出)"}
        if status in ("paused", "max_steps"):
            return {"status": "blocked", "summary": result.output or "需要更多信息", "question": "需要更多信息来继续"}
        if status == "failed":
            return {"status": "failed", "summary": str(getattr(result, "error", "执行失败"))}
        if status == "cancelled":
            return {"status": "dropped", "summary": "已取消"}
        return {"status": "progress", "summary": "执行中"}

    def _format_trigger(self, t: dict) -> str:
        return f"[{t.get('actor') or 'actor'} @ {t.get('source') or 'source'}] {t.get('text', '')}"

    def _format_assessment_input(self, th: dict, batch: list) -> str:
        return (
            f"你是 super-agent 的 Router，正在研判线程 {th['key']} 的一批触发。\n"
            "对每批触发作出一个决定：\n"
            "- 接受（accept）：产出一个自包含的 task 描述，交由 Worker 执行\n"
            "- 忽略（ignore）：这批触发不需处理\n\n"
            f"[触发批次]\n" + "\n".join(self._format_trigger(t) for t in batch) +
            "\n\n请决定："
        )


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
