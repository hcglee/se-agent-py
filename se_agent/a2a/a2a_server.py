"""A2A（Agent2Agent）协议暴露侧（对齐 TS src/a2a/a2a-server.ts 的映射契约，零第三方
依赖：stdlib ThreadingHTTPServer + 后台事件循环）——把本地 agent 挂上 HTTP，任何 A2A
客户端（其他框架的 agent、命令行、另一个 se-agent 实例）都能发现并调用它。

定位：组合层适配器，零内核改动。与 MCP 接入同级；自研 LLM 协议层与内核保持零依赖。

映射契约（一次委派 = 一个 A2A task）：
  execute 开始        → status-update(WORKING)     （协议要求首事件）
  run 结束 completed  → artifact(result 文本) + status-update(COMPLETED)
  run 结束 failed     → status-update(FAILED)
  run 结束 cancelled  → status-update(CANCELED)
  tasks/cancel        → abort 级联到 agent.run，由 execute 统一收尾发 CANCELED

说明：A2A 线上没有 token 级流式事件，llm_text_delta 不逐条转发（避免污染协议流）；
最终输出整体作为 artifact 发布。协议面覆盖 AgentCard 发现 + JSON-RPC
（message/send / message/stream / tasks/cancel）——足够被 se-agent 自身的
create_a2a_agent 及兼容客户端消费；完整 task 生命周期存储请接入官方 a2a-sdk。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional


DEFAULT_PORT = 4126
DEFAULT_TIMEOUT_MS = 120000

WORKING = "working"
COMPLETED = "completed"
FAILED = "failed"
CANCELED = "canceled"
INPUT_REQUIRED = "input-required"


def _text_part(text: str) -> Dict[str, Any]:
    return {"text": text}


def _parts_to_text(parts: List[Dict[str, Any]]) -> str:
    out = []
    for p in parts or []:
        t = p.get("text")
        if isinstance(t, str) and t:
            out.append(t)
    return "\n".join(out)


def _status_of(state: str, message: Optional[str] = None) -> Dict[str, Any]:
    status: Dict[str, Any] = {"state": state, "timestamp": _iso_now()}
    if message is not None:
        status["message"] = {
            "messageId": f"status-{uuid.uuid4().hex}",
            "role": "agent",
            "parts": [_text_part(message)],
        }
    return status


def _iso_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


def _to_skills(name: str, skills: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    if skills:
        return [
            {
                "id": s.get("id", ""),
                "name": s.get("name", ""),
                "description": s.get("description", ""),
                "tags": s.get("tags") or [],
                "examples": s.get("examples") or [],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain"],
            }
            for s in skills
        ]
    return [
        {
            "id": "delegate",
            "name": name,
            "description": f"把任务委派给 {name}，返回其最终输出",
            "tags": ["agent"],
            "examples": [],
            "inputModes": ["text/plain"],
            "outputModes": ["text/plain"],
        }
    ]


class A2aServer(dict):
    """serve_a2a 的句柄：card 可直接喂给 create_a2a_agent / 任意 A2A 客户端。

    字段：port / url / card；close() 关闭 HTTP server（等待连接排空）。
    """

    @property
    def port(self) -> int:
        return self["port"]

    @property
    def url(self) -> str:
        return self["url"]

    @property
    def card(self) -> Dict[str, Any]:
        return self["card"]

    def close(self) -> None:
        self["close"]()


class _ActiveRun:
    def __init__(self) -> None:
        self.future: Optional[asyncio.Future] = None
        self.run_handle: Any = None


class _A2aHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # 静默默认访问日志
        pass

    # ---------- HTTP 基础 ----------

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    # ---------- 路由 ----------

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/.well-known/agent-card.json":
            self._send_json(200, self.server.card)  # type: ignore[attr-defined]
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in ("/", "/v1/message:send", "/v1/message:stream"):
            self._send_json(404, {"error": "not found"})
            return
        try:
            req = json.loads(self._read_body().decode("utf-8"))
        except Exception:  # noqa: BLE001
            self._send_json(400, {"error": "invalid JSON body"})
            return
        if self.path.startswith("/v1/"):  # REST 传输 → 与 JSON-RPC 同一处理（共享任务状态）
            self._handle_rest(req)
            return
        method = req.get("method")
        request_id = req.get("id")
        try:
            if method == "message/send":
                result = self._run_task_sync(req.get("params") or {}, stream=False)
                self._send_json(200, {"jsonrpc": "2.0", "id": request_id, "result": result})
            elif method == "message/stream":
                self._handle_message_stream(req.get("params") or {}, request_id)
            elif method == "tasks/cancel":
                task_id = (req.get("params") or {}).get("id", "")
                cancelled = self.server.cancel_task(task_id)  # type: ignore[attr-defined]
                task = self.server.build_task_snapshot(task_id)  # type: ignore[attr-defined]
                self._send_json(200, {"jsonrpc": "2.0", "id": request_id, "result": task})
            else:
                self._send_json(200, {
                    "jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": f"method not supported: {method}"},
                })
        except Exception as e:  # noqa: BLE001
            self._send_json(200, {
                "jsonrpc": "2.0", "id": request_id,
                "error": {"code": -32603, "message": str(e)},
            })

    def _handle_rest(self, req: Dict[str, Any]) -> None:
        cfg = req.get("config") or {}
        message = req.get("message") or req.get("params", {}).get("message") if isinstance(req.get("params"), dict) else req.get("message")
        if cfg.get("returnTaskImmediately"):
            task_id = f"task-{uuid.uuid4().hex[:8]}"
            self.server.spawn_task(task_id, message)  # type: ignore[attr-defined]
            self._send_json(200, {"id": task_id, "status": _status_of(WORKING), "artifacts": []})
            return
        result = self._run_task_sync({"message": message}, stream=False)
        self._send_json(200, result)

    # ---------- 任务执行 ----------

    def _extract_input(self, params: Dict[str, Any]) -> str:
        message = params.get("message") or {}
        return _parts_to_text(message.get("parts") or [])

    def _run_task_sync(self, params: Dict[str, Any], stream: bool) -> Dict[str, Any]:
        """message/send：整段执行，返回终态 task。"""
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        context_id = ((params.get("message") or {}).get("contextId")) or f"ctx-{uuid.uuid4().hex[:8]}"
        input_text = self._extract_input(params)
        state, output, message = self._await_run(task_id, context_id, input_text)
        task: Dict[str, Any] = {
            "id": task_id,
            "contextId": context_id,
            "status": _status_of(state, message),
            "artifacts": [],
        }
        if output and state == COMPLETED:
            task["artifacts"] = [{
                "artifactId": f"artifact-{task_id}",
                "name": "result",
                "description": f"{self.server.agent_name} 的最终输出",  # type: ignore[attr-defined]
                "parts": [_text_part(output)],
            }]
        return task

    def _await_run(self, task_id: str, context_id: str, input_text: str):
        """在服务端事件循环里执行 agent.run，返回 (state, output, message)。"""
        loop = self.server.loop  # type: ignore[attr-defined]
        timeout_ms = self.server.timeout_ms  # type: ignore[attr-defined]
        entry = _ActiveRun()
        self.server.register_active(task_id, entry)  # type: ignore[attr-defined]
        fut = asyncio.run_coroutine_threadsafe(
            self.server.execute_agent(input_text, context_id, timeout_ms, entry), loop)  # type: ignore[attr-defined]
        entry.future = fut
        try:
            status, output, message = fut.result()
        finally:
            self.server.remove_active(task_id)  # type: ignore[attr-defined]
        return status, output, message

    def _handle_message_stream(self, params: Dict[str, Any], request_id: Any) -> None:
        """message/stream：SSE 逐事件推送 task 生命周期（working → artifact → 终态）。"""
        task_id = f"task-{uuid.uuid4().hex[:8]}"
        context_id = ((params.get("message") or {}).get("contextId")) or f"ctx-{uuid.uuid4().hex[:8]}"
        input_text = self._extract_input(params)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        def sse(payload: Dict[str, Any]) -> None:
            payload.setdefault("jsonrpc", "2.0")
            payload["id"] = request_id
            self.wfile.write(f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.flush()

        def task_payload(state: str, artifacts: Optional[List[Dict[str, Any]]] = None, final: bool = False, message: Optional[str] = None) -> Dict[str, Any]:
            task: Dict[str, Any] = {"id": task_id, "contextId": context_id, "status": _status_of(state, message), "artifacts": artifacts or []}
            if final:
                task["final"] = True
            return {"result": task}

        # 首事件：WORKING（协议要求首事件必须是 task/status）
        sse(task_payload(WORKING))
        state, output, message = self._await_run(task_id, context_id, input_text)
        if output and state == COMPLETED:
            artifact = {
                "artifactId": f"artifact-{task_id}",
                "name": "result",
                "description": f"{self.server.agent_name} 的最终输出",  # type: ignore[attr-defined]
                "parts": [_text_part(output)],
            }
            sse({"result": {"id": task_id, "contextId": context_id, "status": _status_of(state), "artifacts": [artifact], "final": False}})
        sse(task_payload(state, final=True, message=message))
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def serve_a2a(options: Dict[str, Any]) -> A2aServer:
    """把本地 agent 挂为 A2A server（同步阻塞式启动后台线程；返回 A2aServer 句柄）。

    options：agent（AnyAgent）/ skills / card {name, description, version} /
    port（默认 4126，传 0 用临时端口）/ host（默认 127.0.0.1）/ rest / timeout_ms。
    """
    agent = options["agent"]
    port = options.get("port", DEFAULT_PORT)
    host = options.get("host", "127.0.0.1")
    timeout_ms = options.get("timeoutMs", options.get("timeout_ms", DEFAULT_TIMEOUT_MS))

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    async def execute_agent(input_text: str, context_id: str, timeout: int, entry: Optional[_ActiveRun] = None):
        """跑一次 run（带超时/取消），返回 (state, output, message)。"""
        if not input_text:
            return FAILED, "", "空输入"
        run = agent.run(input_text, {"sessionId": f"a2a:{context_id}"})
        if entry is not None:
            entry.run_handle = run
        started = time.time()
        try:
            while True:
                remain = timeout / 1000 - (time.time() - started)
                if remain <= 0:
                    run.abort(f"超时（{timeout}ms）")
                    raise TimeoutError(f"超时（{timeout}ms）")
                try:
                    result = await asyncio.wait_for(_await_result(run), timeout=remain)
                    break
                except asyncio.TimeoutError:
                    continue
        except (TimeoutError, asyncio.CancelledError):
            return CANCELED, "", "任务超时或被取消"
        status = getattr(result, "status", None) or (result.get("status") if isinstance(result, dict) else None)
        output = getattr(result, "output", None) if not isinstance(result, dict) else result.get("output")
        if status == "completed":
            return COMPLETED, output or "", None
        if status == "cancelled":
            return CANCELED, "", "任务被取消"
        err = getattr(result, "error", None) if not isinstance(result, dict) else result.get("error")
        return FAILED, "", f"执行失败：{err or status}"

    async def _await_result(run: Any):
        return await run

    name = (options.get("card") or {}).get("name") or agent.name
    description = (options.get("card") or {}).get("description") or f"{name}（se-agent 暴露的 A2A agent）"
    version = (options.get("card") or {}).get("version") or "1.0.0"

    card: Dict[str, Any] = {
        "name": name,
        "description": description,
        "version": version,
        "supportedInterfaces": [
            {"url": "", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"},
        ],
        "capabilities": {"streaming": True},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": _to_skills(name, options.get("skills")),
    }

    httpd = ThreadingHTTPServer((host, port), _A2aHandler)
    actual_port = httpd.server_address[1]
    url = f"http://{'localhost' if host in ('0.0.0.0', '') else host}:{actual_port}/"
    for iface in card["supportedInterfaces"]:
        iface["url"] = url

    # 服务端共享状态
    httpd.card = card  # type: ignore[attr-defined]
    httpd.loop = loop  # type: ignore[attr-defined]
    httpd.agent_name = name  # type: ignore[attr-defined]
    httpd.timeout_ms = timeout_ms  # type: ignore[attr-defined]
    active: Dict[str, _ActiveRun] = {}

    def register_active(task_id: str, entry: _ActiveRun) -> None:
        active[task_id] = entry

    def remove_active(task_id: str) -> None:
        active.pop(task_id, None)

    def cancel_task(task_id: str) -> bool:
        entry = active.get(task_id)
        if entry and entry.run_handle is not None:
            entry.run_handle.abort("cancelled")
            return True
        if entry and entry.future is not None:
            entry.future.cancel()
            return True
        return False

    def build_task_snapshot(task_id: str) -> Dict[str, Any]:
        return {"id": task_id, "contextId": task_id, "status": _status_of(CANCELED), "artifacts": []}

    def spawn_task(task_id: str, message: Dict[str, Any]) -> None:
        input_text = _parts_to_text((message or {}).get("parts") or [])
        entry = _ActiveRun()
        register_active(task_id, entry)
        fut = asyncio.run_coroutine_threadsafe(
            execute_agent(input_text, task_id, timeout_ms), loop)
        entry.future = fut

    httpd.register_active = register_active  # type: ignore[attr-defined]
    httpd.remove_active = remove_active  # type: ignore[attr-defined]
    httpd.cancel_task = cancel_task  # type: ignore[attr-defined]
    httpd.build_task_snapshot = build_task_snapshot  # type: ignore[attr-defined]
    httpd.spawn_task = spawn_task  # type: ignore[attr-defined]
    httpd.execute_agent = execute_agent  # type: ignore[attr-defined]

    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    def close() -> None:
        httpd.shutdown()
        httpd.server_close()
        loop.call_soon_threadsafe(loop.stop)

    return A2aServer(port=actual_port, url=url, card=card, close=close)
