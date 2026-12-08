"""A2A 协议消费侧（对齐 TS src/a2a/a2a-agent.ts 的映射契约）：把远端 A2A agent 包装成
AgentLike——远端 agent 进入委派树成为普通子节点（parentRunId 溯源、abort 级联与原生子
agent 一致）。

定位：组合层适配器。裸 HTTP 适配"自己人"的任意 API（create_remote_agent /
create_foreign_agent）；本版走标准 A2A 协议（AgentCard 发现、JSON-RPC 传输、task
生命周期），能接任何框架的 A2A server。

协议映射（一个 A2A task → 一次调用）：
  message/stream（优先，SSE）→ 消费 status-update / artifact-update
  artifact 最终 parts 文本为输出；无 artifact 时取 agent message 文本
  FAILED/CANCELED 无输出 → 失败；流式不可用降级 message/send
  abort → per-call 取消 + tasks/cancel（拿到 taskId 后）
"""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

from ..core.errors import SEError

DEFAULT_TIMEOUT_MS = 120000


def _parts_to_text(parts: List[Dict[str, Any]]) -> str:
    out = []
    for p in parts or []:
        t = p.get("text")
        if isinstance(t, str) and t:
            out.append(t)
    return "\n".join(out)


def create_a2a_agent(options: Dict[str, Any]) -> Any:
    """连接远端 A2A agent：

        remote = create_a2a_agent({"baseUrl": "http://localhost:4126"})
        org 里当作普通成员挂载（AgentLike）
    """
    import httpx

    base_url: str = options["baseUrl"].rstrip("/")
    name: Optional[str] = options.get("name")
    headers: Dict[str, str] = options.get("headers") or {}
    timeout_ms: int = options.get("timeoutMs", options.get("timeout_ms", DEFAULT_TIMEOUT_MS))

    class _RunHandle:
        def __init__(self, input_text: str, opts: Optional[dict] = None) -> None:
            self._input = input_text
            self._opts = opts or {}
            self.run_id = uuid.uuid4().hex
            self._task_id: Optional[str] = None
            self._aborted = False
            self._future = self._execute()

        def abort(self, reason: Optional[str] = None) -> None:
            self._aborted = True
            # 拿到 taskId 后同步 cancelTask（超时/父取消另有兜底）
            if self._task_id:
                try:
                    import asyncio

                    asyncio.get_running_loop().create_task(self._cancel_task())
                except RuntimeError:
                    pass

        async def _cancel_task(self) -> None:
            try:
                async with httpx.AsyncClient(timeout=10) as client:
                    await client.post(base_url + "/", json={
                        "jsonrpc": "2.0", "id": f"cancel-{uuid.uuid4().hex[:8]}",
                        "method": "tasks/cancel",
                        "params": {"id": self._task_id},
                    }, headers=headers)
            except Exception:  # noqa: BLE001
                pass

        async def _execute(self) -> Any:
            async with httpx.AsyncClient(timeout=timeout_ms / 1000) as client:
                # AgentCard 发现（拿节点名）
                agent_name = name
                if agent_name is None:
                    card_res = await client.get(base_url + "/.well-known/agent-card.json", headers=headers)
                    if card_res.status_code != 200:
                        raise SEError(f"A2A AgentCard 发现失败：HTTP {card_res.status_code}（{base_url}）")
                    agent_name = (card_res.json() or {}).get("name") or "a2a-agent"

                message = {
                    "messageId": uuid.uuid4().hex,
                    "role": "user",
                    "parts": [{"text": self._input}],
                    "contextId": f"ctx-{uuid.uuid4().hex[:8]}",
                }
                if self._opts.get("context"):
                    message["metadata"] = self._opts["context"]

                output = ""
                seen_final: Optional[str] = None
                # 优先 message/stream（SSE）
                try:
                    async with client.stream(
                        "POST", base_url + "/",
                        json={"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/stream", "params": {"message": message}},
                        headers=headers,
                    ) as resp:
                        if resp.status_code != 200:
                            raise SEError(f"A2A message/stream 失败：HTTP {resp.status_code}")
                        async for line in resp.aiter_lines():
                            if self._aborted:
                                break
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if not data or data == "[DONE]":
                                continue
                            try:
                                payload = json.loads(data)
                            except Exception:  # noqa: BLE001
                                continue
                            result = payload.get("result")
                            if not isinstance(result, dict):
                                continue
                            if result.get("id") and not self._task_id:
                                self._task_id = result["id"]
                            state = (result.get("status") or {}).get("state")
                            if state in ("completed", "failed", "canceled", "input-required"):
                                seen_final = state
                            for artifact in result.get("artifacts") or []:
                                text = _parts_to_text(artifact.get("parts") or [])
                                if text:
                                    output = text  # append 分片语义按整段覆盖
                            msg = (result.get("status") or {}).get("message")
                            if msg:
                                text = _parts_to_text(msg.get("parts") or [])
                                if text:
                                    output = text
                except SEError:
                    if self._aborted:
                        raise SEError(f"远端 A2A agent {agent_name} 的任务被取消")
                    raise
                except Exception:  # noqa: BLE001
                    # 流式不可用 → 降级 message/send
                    resp = await client.post(base_url + "/", json={
                        "jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "message/send",
                        "params": {"message": message},
                    }, headers=headers)
                    result = resp.json().get("result") or {}
                    state = (result.get("status") or {}).get("state")
                    if state in ("completed", "failed", "canceled", "input-required"):
                        seen_final = state
                    for artifact in result.get("artifacts") or []:
                        text = _parts_to_text(artifact.get("parts") or [])
                        if text:
                            output = text

                if self._aborted:
                    raise SEError(f"远端 A2A agent {agent_name} 的任务被取消")
                if not output:
                    if seen_final == "canceled":
                        raise SEError(f"远端 A2A agent {agent_name} 的任务被取消")
                    if seen_final == "failed":
                        raise SEError(f"远端 A2A agent {agent_name} 执行失败")
                    raise SEError(f"远端 A2A agent {agent_name} 未返回任何文本输出")
                if seen_final == "input-required":
                    output += "\n（远端 agent 要求补充输入，仅返回以上部分结果）"
                return {"status": "completed", "output": output}

        def __await__(self):
            return self._future.__await__()

        def __aiter__(self):
            return self._aiter()

        async def _aiter(self):
            yield await self._future

        def interrupt(self, reason: Optional[str] = None) -> None:
            pass

        def inject(self, content: Any) -> None:
            pass

        def resume(self, id: str, data: Any) -> None:
            pass

    class _Agent:
        pass

    a = _Agent()
    a.name = name or "a2a-agent"
    a.url = base_url

    def run(input_text: str, opts: Optional[dict] = None) -> _RunHandle:
        return _RunHandle(input_text, opts)

    a.run = run
    return a
