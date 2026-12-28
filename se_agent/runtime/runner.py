"""RunEngine：单次 run 的引擎，也是全框架唯一的状态机（对齐 TS src/runtime/runner.ts）。
- 事件驱动：所有行为通过 SEEvent 闭式联合对外表达，AgentRun 只是被动事件视图
- 流式止步于 rawCall：策略与循环逻辑只见累积完成的 LLMResponse
- Middleware 分阶段洋葱链：on_llm_call 包裹每次 LLM 调用，on_acting 包裹每轮工具执行
- abort 立即取消 / interrupt 优雅暂停 / inject 随时插话（下一轮 LLM 立即可见）
- 事件缓冲上限 + 溢出落盘 + seq 断点重放（run.from_seq(seq)）
- 非致命告警（RunWarning）与结构化错误摘要（ErrorSummary）
- 每步持久化（store 未配置时为空操作）；失败/取消时保留 partial_output
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

from ..core.errors import (
    CancelledError,
    MaxStepsError,
    PauseSignal,
    SEError,
    is_abort_like,
    to_error_summary,
)
from ..core.types.content import text_content_of
from ..core.types.events import SEEvent, SEEventBase, to_event
from ..core.types.llm import (
    ChatMessage,
    FinishReason,
    LLMRequest,
    LLMResponse,
    TokenUsage,
)
from ..core.types.run import AgentRunResult, AgentState, RunContext, RunWarning, StepOutcome
from ..core.types.storage import PersistedRunInit
from .tool_executor import ExecutionOutcome, ToolExecutor


DEFAULT_HEARTBEAT_SEC = 15
# 事件溢出日志的默认目录（超限才写入；OS 临时目录随系统清理）
DEFAULT_EVENT_SPILL_DIR = os.path.join(tempfile.gettempdir(), "se-agent-events")

_BASE_KEYS = ("ts", "runId", "parentRunId", "agentName", "sessionId", "seq", "type")


def _jsonify(o: Any) -> Any:
    """事件 → JSON-safe（pydantic 模型转 dict，其余透传/降级 str）。"""
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    if isinstance(o, dict):
        return {str(k): _jsonify(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonify(v) for v in o]
    dump = getattr(o, "model_dump", None)
    if callable(dump):
        try:
            return dump(mode="json")
        except Exception:  # noqa: BLE001
            pass
    return str(o)


# ---------- RunContext 构造 ----------

class _RunContext(RunContext):
    def __init__(self, **kwargs) -> None:
        for k, v in kwargs.items():
            setattr(self, k, v)
        if not hasattr(self, "emit"):
            self.emit = lambda name, payload=None: None
        if not hasattr(self, "suspend"):
            self.suspend = lambda opts=None: asyncio.Future()


# ---------- AgentRun 句柄 ----------

class _AgentRun:
    """运行句柄：await 拿结果 / async for 消费事件 / abort·interrupt·inject·resume 控制 /
    from_seq 断点重放。"""

    def __init__(self, engine: "RunEngine", coro: Any) -> None:
        self.run_id = engine.run_id
        self._engine = engine
        self._future = asyncio.ensure_future(coro)

    def abort(self, reason: Optional[str] = None) -> None:
        self._engine.controller.abort(reason or "运行已取消")
        if not self._future.done():
            try:
                self._future.cancel()
            except Exception:  # noqa: BLE001
                pass

    def interrupt(self, reason: Optional[str] = None) -> None:
        self._engine.controller.interrupt(reason)

    def inject(self, content: Any) -> None:
        self._engine._injector.add(content)

    def resume(self, id: str, data: Any) -> None:
        self._engine.resume_suspend(id, data)

    def from_seq(self, seq: int):
        """断点重放：从指定 seq 开始消费——溢出磁盘日志 → 内存窗口 → 实时流。"""
        self._engine._cursor_seq = max(1, seq)
        return self._engine.iter_events()

    def __await__(self):
        # task 可能在首个执行步之前被 cancel（此时协程内 try 未生效）：
        # await 侧统一转换为 cancelled 结果，保证句柄语义稳定
        async def _wait():
            try:
                return await self._future
            except asyncio.CancelledError:
                ctrl = self._engine.controller
                if ctrl.signal.cancelled or getattr(ctrl, "_aborted", False):
                    return AgentRunResult(
                        run_id=self.run_id,
                        status="cancelled",
                        steps=self._engine.state.step,
                        error=CancelledError(ctrl.abort_reason),
                        partial_output=self._engine._last_assistant_text(),
                    )
                raise

        return _wait().__await__()

    def __aiter__(self):
        return self._engine.iter_events()


class _Controller:
    """abort/interrupt 控制 + 外部取消信号视图（事件队列在 RunEngine）。"""

    def __init__(self) -> None:
        self._aborted = False
        self._reason: Optional[str] = None
        self._interrupt_reason: Optional[str] = None
        self.external: Optional[Any] = None  # RunOptions.signal（有 cancelled 属性的外部取消信号）

    @property
    def signal(self) -> "_Signal":
        return _Signal(self)

    def abort(self, reason: Optional[str] = None) -> None:
        if self._aborted:
            return
        self._aborted = True
        self._reason = reason

    def interrupt(self, reason: Optional[str] = None) -> None:
        self._interrupt_reason = reason

    @property
    def interrupt_reason(self) -> Optional[str]:
        return self._interrupt_reason

    @property
    def abort_reason(self) -> str:
        if self._reason:
            return self._reason
        if self.external is not None and getattr(self.external, "reason", None):
            return str(self.external.reason)
        return "运行已取消"


class _Signal:
    def __init__(self, ctrl: _Controller) -> None:
        self._ctrl = ctrl

    @property
    def cancelled(self) -> bool:
        if self._ctrl._aborted:
            return True
        ext = self._ctrl.external
        return bool(ext is not None and getattr(ext, "cancelled", False))

    @property
    def reason(self) -> Optional[str]:
        if self._ctrl._reason:
            return self._ctrl._reason
        ext = self._ctrl.external
        return getattr(ext, "reason", None) if ext is not None else None

    def is_set(self) -> bool:
        return self.cancelled


class _Injector:
    def __init__(self) -> None:
        self._pending: List[Any] = []

    def add(self, content: Any) -> None:
        self._pending.append(content)

    def drain(self) -> List[Any]:
        out = list(self._pending)
        self._pending.clear()
        return out


# ---------- RunEngine ----------


class RunEngine:
    def __init__(
        self,
        deps: Dict[str, Any],
        init: Dict[str, Any],
    ) -> None:
        self.deps = deps
        self.init = init
        self.run_id = uuid.uuid4().hex
        self.controller = _Controller()
        self.controller.external = init.get("externalSignal")
        self._injector = _Injector()
        self._buffered: List[SEEvent] = []
        self._waiters: List[asyncio.Future] = []
        self._closed = False
        self._usage = TokenUsage()
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._last_emit_at = time.time()
        self._increment: List[Any] = []
        self._last_result: Optional[AgentRunResult] = None
        # 非致命告警（persist/memory 失败等）；随 AgentRunResult.warnings 透出
        self.warnings: List[RunWarning] = []
        # 事件缓冲上限（0 = 无界）
        self._max_buffered = int(deps.get("maxBuffered", 2000) or 0)
        self._buffer_warned = False
        # 事件序号计数器（run 内从 1 单调递增；emit 时填充）
        self._seq_counter = 0
        # 消费游标：下一个要交付的事件 seq（from_seq 重置，断点重放用）
        self._cursor_seq = 1
        # 溢出日志（NDJSON 每行一个完整事件）
        self._spill_dir = deps.get("eventSpillDir")
        self._spill_path: Optional[str] = None
        self._spilled_count = 0
        self._spill_bytes = 0
        self._spill_dir_ready = False
        self._spill_writes: Optional[asyncio.Task] = None
        self._spill_loaded_bytes = -1
        self._spill_map: Dict[int, Dict[str, Any]] = {}
        # A 路线进程内挂起等待点：run.resume(id, data) 投喂数据后 resolve
        self._suspend_waiters: Dict[str, Dict[str, Any]] = {}
        # 解析后的恢复信息：直接快照在构造时确定；store 路线在 boot 异步解析后确定
        resume = init.get("resume")
        direct = resume if (resume and "state" in resume) else None
        self.resume_info: Optional[Dict[str, Any]] = direct
        self.resume_data: Dict[str, Any] = (direct or {}).get("resumeData") or {}
        self._consumed_old_snapshot = False
        # state
        if direct:
            self.state: AgentState = direct["state"]
        else:
            self.state = AgentState(status="running", messages=[], step=0, data={})
        self.state.status = "running"
        # ctx
        self.ctx = _RunContext(
            run_id=self.run_id,
            parent_run_id=init.get("parentRunId"),
            session_id=init.get("sessionId", "default"),
            agent_name=deps["config"].name,
            user_id=init.get("userId"),
            step=direct["state"].step if direct else 0,
            depth=init.get("depth", 0),
            signal=self.controller.signal,
            logger=deps.get("logger"),
            input=_extract_input(init.get("input")),
            workspace=init.get("workspace") or deps.get("workspace"),
            vars=init.get("vars"),
            context=init.get("context"),
            resumed=bool(direct),
            suspend=lambda opts=None: self.handle_suspend(opts),
            emit=lambda name, payload=None: self.emit({"type": "custom", "name": name, "payload": payload}),
        )
        self.sctx = type("Sctx", (), {"state": self.state, "run": self.ctx, "tools": deps["registry"]})()
        self.executor = ToolExecutor(
            deps["registry"],
            self.emit,
            {
                "parallel": init.get("parallelOverride", deps.get("parallelToolCalls", False)),
                "background": deps.get("backgroundTasks"),
                "backgroundEnabled": deps.get("backgroundEnabled", False),
                "backgroundThresholdMs": deps.get("backgroundThresholdMs", 2000),
            },
        )
        # middleware chain + attach structured output
        self.middleware_chain = list(deps.get("middleware", []))
        self._structured_attached = False
        self.attach_structured_middleware()
        self.rebucket()
        # 主任务：startGate（同会话排队闸门）settle 后才 boot
        self.promise = asyncio.create_task(self._run_task())

    # ---------- 组装中间件 ----------

    def rebucket(self) -> None:
        self.llm_middlewares = [m.on_llm_call for m in self.middleware_chain if getattr(m, "on_llm_call", None)]
        self.acting_middlewares = [m.on_acting for m in self.middleware_chain if getattr(m, "on_acting", None)]
        self.run_middlewares = [m.on_run for m in self.middleware_chain if getattr(m, "on_run", None)]

    def attach_structured_middleware(self) -> None:
        if not self.init.get("schema") or self._structured_attached:
            return
        from ..middleware.structured_output_middleware import StructuredOutputMiddleware

        mw = StructuredOutputMiddleware(self.init["schema"])
        # registry 去重注册 tools
        for t in getattr(mw, "tools", []) or []:
            if not self.deps["registry"].has(t.name):
                self.deps["registry"].register(t)
        self.middleware_chain.append(mw)
        self._structured_attached = True

    # ---------- Boot ----------

    async def _run_task(self) -> AgentRunResult:
        # 启动闸门（同会话串行排队）：前一个同会话 run 终态并收尾后才 boot；闸门不 reject
        gate = self.init.get("startGate")
        if gate is not None:
            try:
                await gate
            except Exception:  # noqa: BLE001
                pass
        try:
            # 排队期间被 abort（同会话串行排队/外部取消）：不进主循环，直接按取消收场
            if self.controller.signal.cancelled:
                self._close_queue()
                return await self.fail_or_cancel(CancelledError(self.controller.abort_reason))
            result = await self.boot()
            return self._with_warnings(result)
        except asyncio.CancelledError:
            return await self.fail_or_cancel(CancelledError(self.controller.abort_reason or "运行已取消"))
        except Exception as e:  # noqa: BLE001
            return await self.fail_or_cancel(e)

    async def boot(self) -> AgentRunResult:
        # store 跨进程恢复路线：引擎启动前加载挂起快照，回填派生字段
        resume = self.init.get("resume")
        load_form = resume.get("load") if (resume and "load" in resume) else None
        if load_form is not None:
            snap = await load_form()
            self.resume_info = {
                "state": snap["state"],
                "pending": snap["pending"],
                "resumeData": resume.get("resumeData") or {},
                "resumedFrom": snap.get("runId"),
            }
            self.resume_data = dict(self.resume_info["resumeData"])
            self.state = snap["state"]
            self.state.status = "running"
            self.ctx.resumed = True
            # 回填派生字段：store 路线 input/parentRunId/depth/init 子集在快照加载后才可知
            snap_init = snap.get("init") or {}
            self.init["input"] = snap_init.get("input", "")
            self.init["depth"] = snap_init.get("depth", 0)
            if snap_init.get("parentRunId"):
                self.init["parentRunId"] = snap_init["parentRunId"]
            if snap_init.get("schema"):
                self.init["schema"] = snap_init["schema"]
                self.attach_structured_middleware()
            for key, target in (
                ("providerOptions", "providerOptions"),
                ("streamOverride", "streamOverride"),
                ("parallelOverride", "parallelOverride"),
                ("heartbeatOverride", "heartbeatOverride"),
                ("temperature", "temperature"),
                ("maxTokens", "maxTokens"),
            ):
                if snap_init.get(key) is not None:
                    self.init[target] = snap_init[key]
            if snap_init.get("userId"):
                self.init["userId"] = snap_init["userId"]
                self.ctx.user_id = snap_init["userId"]
            self.ctx.input = _extract_input(self.init.get("input"))
            self.ctx.step = self.state.step
            self.ctx.depth = self.init["depth"]
            self.executor = ToolExecutor(
                self.deps["registry"],
                self.emit,
                {
                    "parallel": self.init.get("parallelOverride", self.deps.get("parallelToolCalls", False)),
                    "background": self.deps.get("backgroundTasks"),
                    "backgroundEnabled": self.deps.get("backgroundEnabled", False),
                    "backgroundThresholdMs": self.deps.get("backgroundThresholdMs", 2000),
                },
            )
            self.sctx.state = self.state
        return await self.run_with_middleware()

    def to_agent_run(self) -> _AgentRun:
        return _AgentRun(self, self.promise)

    # ---------- Run 级中间件 ----------

    async def run_with_middleware(self) -> AgentRunResult:
        scope: Any = type("RunScope", (), {})()
        scope.run = self.ctx
        scope.input = self.init.get("input")
        scope.commands = self.init.get("commands")  # API 式命令通道（RunOptions.commands）
        scope.middlewares = self.middleware_chain  # 路由发现：链上声明 command_routes 的中间件接管对应命令
        scope.warnings = self.warnings
        scope.result = None
        scope.messages = None
        scope.error = None

        async def dispatch(i: int, patch: Optional[dict] = None) -> None:
            if patch:
                if patch.get("result") is not None:
                    scope.result = patch["result"]
                if patch.get("input") is not None:
                    # on_run 中间件改写输入（如命令层剥除斜杠行）：begin 与 workspace 落盘
                    # 均以 init["input"] 为准（execute 内），两处同步更新
                    self.init["input"] = patch["input"]
                    self.ctx.input = _extract_input(patch["input"])
                if patch.get("commandMessages"):
                    # 消息协议：命令作为独立 user 消息进入消息栈（execute 在 begin 前落栈）
                    merged = list(self.init.get("commandMessages") or [])
                    merged.extend(patch["commandMessages"])
                    self.init["commandMessages"] = merged
            if i >= len(self.run_middlewares):
                scope.result = await self.execute()
                scope.messages = self._increment
                return
            mw = self.run_middlewares[i]

            async def next(next_patch: Optional[dict] = None) -> None:
                await dispatch(i + 1, next_patch)

            await mw(scope, next)

        await dispatch(0)
        return scope.result

    # ---------- 事件队列（缓冲上限 + 溢出落盘 + seq 断点重放） ----------

    def emit(self, seed: dict) -> None:
        self._last_emit_at = time.time()
        base = SEEventBase(
            ts=time.time(),
            run_id=self.run_id,
            parent_run_id=self.init.get("parentRunId"),
            agent_name=self.deps["config"].name,
            session_id=self.init.get("sessionId", "default"),
        )
        ev = to_event(base, seed)
        self._seq_counter += 1
        ev.seq = self._seq_counter
        bus = self.deps.get("eventBus")
        if bus:
            bus.emit(ev)
        # run 已结束（如后台任务晚于 run 完成）时不再入队，避免缓冲无限增长
        if self._closed:
            return
        # 一律入窗（保证溢出日志是无缺口连续前缀），再唤醒停在 live 边缘的消费协程
        if self._max_buffered > 0 and len(self._buffered) >= self._max_buffered:
            self._evict_oldest()
        self._buffered.append(ev)
        self._wake()

    def _wake(self) -> None:
        while self._waiters:
            w = self._waiters.pop(0)
            if not w.done():
                w.set_result(None)
                return

    def _evict_oldest(self) -> None:
        if self._spill_dir:
            self._append_to_spill(self._buffered.pop(0))
            return
        # 未配置溢出目录：丢弃最旧 text_delta（终态/工具/LLM 事件永不丢）
        for i, e in enumerate(self._buffered):
            if e.type == "llm_text_delta":
                self._buffered.pop(i)
                if not self._buffer_warned:
                    self._buffer_warned = True
                    logger = self.deps.get("logger")
                    if logger:
                        try:
                            logger.warn(
                                "事件缓冲达到上限且未配置溢出目录（event_spill_dir），已开始丢弃最旧的 llm_text_delta；"
                                "建议配置溢出目录（零丢弃 + 断点重放）或调大 max_buffered"
                            )
                        except Exception:  # noqa: BLE001
                            pass
                return

    def _append_to_spill(self, ev: SEEvent) -> None:
        if not self._spill_dir:
            return
        if ev.seq is None or ev.seq <= self._spilled_count:
            return  # 已落盘
        line = json.dumps(_jsonify(_event_to_dict(ev)), ensure_ascii=False) + "\n"
        self._spill_bytes += len(line.encode("utf-8"))
        self._spilled_count = ev.seq or 0
        if not self._spill_path:
            self._spill_path = os.path.join(self._spill_dir, f"{self.run_id}.ndjson")
        path = self._spill_path
        spill_dir = self._spill_dir
        logger = self.deps.get("logger")
        prev = self._spill_writes

        async def _write() -> None:
            try:
                if prev is not None:
                    try:
                        await prev
                    except Exception:  # noqa: BLE001
                        pass
                if not self._spill_dir_ready:
                    os.makedirs(spill_dir, exist_ok=True)
                    self._spill_dir_ready = True
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except Exception as e:  # noqa: BLE001
                if logger:
                    try:
                        logger.warn("事件溢出落盘失败", {"error": str(e)})
                    except Exception:  # noqa: BLE001
                        pass

        self._spill_writes = asyncio.create_task(_write())

    async def _read_spilled(self, seq: int) -> SEEvent:
        # 快照本次等待覆盖的写入量：parse 期间的新驱逐会推进 spill_bytes，
        # 用旧快照对比才能触发下次重载
        snapshot = self._spill_bytes
        if self._spill_writes is not None:
            try:
                await self._spill_writes
            except Exception:  # noqa: BLE001
                pass
        if self._spill_loaded_bytes != snapshot:
            with open(self._spill_path, encoding="utf-8") as f:
                raw = f.read()
            mapping: Dict[int, Dict[str, Any]] = {}
            for line in raw.split("\n"):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                    if item.get("seq") is not None:
                        mapping[item["seq"]] = item
                except Exception:  # noqa: BLE001
                    pass  # 半行损坏跳过（逐行追加保证写入原子性）
            self._spill_map = mapping
            self._spill_loaded_bytes = snapshot
        hit = self._spill_map.get(seq)
        if hit is None:
            raise SEError(f"事件溢出日志缺少 seq={seq}（{self._spill_path}）")
        return _revive_event(hit)

    async def iter_events(self):
        """游标驱动的交付：磁盘日志 → 内存窗口 → 实时等待，逐级回退。"""
        while True:
            # 1) 落盘区（seq ≤ spilled_count）：从溢出日志读
            if self._spill_path and self._cursor_seq <= self._spilled_count:
                ev = await self._read_spilled(self._cursor_seq)
                self._cursor_seq += 1
                yield ev
                continue
            # 2) 内存窗口：交付第一条 seq ≥ 游标的事件
            idx = -1
            for i, e in enumerate(self._buffered):
                if (e.seq or 0) >= self._cursor_seq:
                    idx = i
                    break
            if idx >= 0:
                leaving = self._buffered[: idx + 1]
                del self._buffered[: idx + 1]
                # 被消费的事件同步落盘（若未写过）：磁盘日志保持覆盖到当前交付位置
                for e in leaving:
                    self._append_to_spill(e)
                ev = leaving[-1]
                self._cursor_seq = (ev.seq or self._cursor_seq) + 1
                yield ev
                continue
            # 3) 已关闭且没有更多 → 流结束
            if self._closed and self._cursor_seq > self._seq_counter:
                return
            # 4) 游标已追平实时边缘：等待下一次 emit/关闭唤醒后重新判定
            fut: asyncio.Future = asyncio.Future()
            self._waiters.append(fut)
            try:
                await fut
            except asyncio.CancelledError:
                return

    def _close_queue(self) -> None:
        if self._closed:
            return
        self._closed = True
        # 窗口残余刷盘：保证磁盘日志覆盖到 seq_counter（之后 from_seq 全程可重放）
        if self._spill_dir:
            while self._buffered:
                self._append_to_spill(self._buffered.pop(0))
        while self._waiters:
            w = self._waiters.pop(0)
            if not w.done():
                w.set_result(None)

    def _with_warnings(self, r: AgentRunResult) -> AgentRunResult:
        if self.warnings:
            r.warnings = list(self.warnings)
        return r

    # ---------- 任意点挂起（ctx.suspend） ----------

    async def handle_suspend(self, opts: Optional[dict] = None) -> Any:
        """ctx.suspend 实现：A 进程内等待 / B 持久化挂起（恢复重放时直接返回恢复数据）。"""
        opts = opts or {}
        suspend_id = opts.get("id") or f"susp-{uuid.uuid4().hex[:8]}"
        persist = opts.get("persist", False)
        # B 路线恢复重放：命中恢复数据即直接返回（suspend 点不再暂停）
        if persist and self.resume_data and suspend_id in self.resume_data:
            return self.resume_data[suspend_id]
        self.emit({
            "type": "external_input_required",
            "step": self.ctx.step,
            "id": suspend_id,
            "payload": opts.get("payload"),
            "persist": persist,
        })
        if persist:
            raise PauseSignal(suspend_id)
        # A 路线：进程内等待外部 run.resume(id, data)
        fut: asyncio.Future = asyncio.Future()
        self._suspend_waiters[suspend_id] = {"resolve": fut.set_result, "reject": fut.set_exception}

        async def _on_abort() -> None:
            self._suspend_waiters.pop(suspend_id, None)
            if not fut.done():
                fut.set_exception(CancelledError(self.controller.abort_reason))

        signal = self.controller.signal
        # 轮询式取消感知（abort 可能在等待前发生）：叠加 timeout
        timeout = opts.get("timeoutSec")
        try:
            if timeout:
                return await asyncio.wait_for(_wait_or_cancel(fut, signal), timeout=float(timeout))
            return await _wait_or_cancel(fut, signal)
        except asyncio.TimeoutError:
            self._suspend_waiters.pop(suspend_id, None)
            return None  # 超时：resolve None，由工具自行兜底

    def resume_suspend(self, id: str, data: Any) -> None:
        entry = self._suspend_waiters.get(id)
        if not entry:
            raise SEError(f"挂起点 {id} 不存在或已恢复（run {self.run_id}）")
        self._suspend_waiters.pop(id)
        entry["resolve"](data)

    # ---------- 心跳 ----------

    async def start_heartbeat(self) -> None:
        sec = self.init.get("heartbeatOverride", self.deps.get("heartbeatInterval", DEFAULT_HEARTBEAT_SEC))
        if not sec or sec <= 0:
            return
        interval = min(sec, 1)
        self._last_emit_at = time.time()
        while not self._closed and not self.controller.signal.cancelled:
            await asyncio.sleep(interval)
            if self._closed or self.controller.signal.cancelled:
                break
            if time.time() - self._last_emit_at >= sec:
                self.emit({"type": "heartbeat", "step": self.ctx.step})

    # ---------- 主循环 ----------

    async def execute(self) -> AgentRunResult:
        start_index = len(self.state.messages)
        self._heartbeat_task = asyncio.create_task(self.start_heartbeat())
        try:
            if self.resume_info:
                # 恢复重放：不重新 begin（消息栈已还原），先重放挂起批次再进入主循环。
                # 挂起点的 ctx.suspend 直接 resolve 恢复数据（LangGraph interrupt 语义：
                # 工具从头重放，挂起前副作用需幂等）。
                self.emit({"type": "run_resumed", "resumeData": self.resume_info["resumeData"]})
                await self.persist()
                replay = await self._execute_acting(self.resume_info["pending"]["calls"], self.ctx, self.state)
                if replay.pending_calls:
                    return await self.pause_persist(replay.pending_calls)  # 恢复中再次挂起
                self.state.pending = None
                self.state.step += 1
                self.ctx.step = self.state.step
                self.emit({"type": "step_completed", "step": self.state.step})
                await self.persist()
            else:
                self.emit({"type": "run_started", "input": text_content_of(self.init.get("input"))})
                # 输入文件落 workspace（多模态 parts → 文本占位，纯文本模型也能处理文件）
                ws = getattr(self.ctx, "workspace", None)
                if ws is not None:
                    try:
                        from ..workspace import ingest_input_files

                        new_input, stored = await ingest_input_files(self.init.get("input"), ws)
                        if stored:
                            self.init["input"] = new_input
                            self.ctx.input = _extract_input(new_input)
                            self.emit({"type": "custom", "name": "workspace_files_ingested", "payload": {"files": stored}})
                    except Exception as e:  # noqa: BLE001 —— 落盘失败不中断运行
                        self.warnings.append(RunWarning(kind="workspace", message=f"输入文件落 workspace 失败：{e}", error=str(e)))
                # 消息协议：斜杠命令作为独立 user 消息先于任务消息落栈（模型全程可见，随记忆落盘）
                for cmd_text in self.init.get("commandMessages") or []:
                    self.state.messages.append(ChatMessage(role="user", content=cmd_text))
                # 增量起点记在 begin 前：user 输入属于真实对话轮次，必须进记忆（system 在收尾时滤除）
                start_index = len(self.state.messages)
                await self.deps["strategy"].begin(self.sctx, self.init.get("input"))
                await self.persist()

            while True:
                # 插话（不中断模式）：在每步构建请求前 drain，模型本轮立即可见
                for content in self._injector.drain():
                    msg = ChatMessage(role="user", content=_inject_to_content(content))
                    self.state.messages.append(msg)
                    self.emit({"type": "message_injected", "step": self.state.step, "message": msg, "mode": "inject"})
                if self.controller.signal.cancelled:
                    raise CancelledError(self.controller.abort_reason)
                # 优雅中断：在步骤边界挂起（当前无未完成动作，状态一致）
                if self.controller.interrupt_reason:
                    return await self.pause_result()

                if self.state.step >= self.deps.get("maxSteps", 10):
                    if self.deps.get("onMaxSteps") == "force_answer":
                        req = self.apply_run_overrides(await self.deps["strategy"].build_request(self.sctx))
                        req.tools = None  # 剥掉全部工具；结构化中间件会在 on_llm_call 重新附加虚拟工具
                        response = await self.call_llm(req, self.state.step)
                        self.state.messages.append(response.message)
                        self.accumulate_usage(response.usage)
                        self.emit_llm_response(response, self.state.step)
                        return await self.finish_result(text_content_of(response.message.content))
                    raise MaxStepsError(self.deps.get("maxSteps", 10))

                self.emit({"type": "step_started", "step": self.state.step})
                request = self.apply_run_overrides(await self.deps["strategy"].build_request(self.sctx))
                tool_names = []
                for t in (request.tools or []):
                    if isinstance(t, dict):
                        tool_names.append(t.get("name", ""))
                    else:
                        tool_names.append(getattr(t, "name", ""))
                self.emit({"type": "llm_request", "step": self.state.step, "model": request.model or self.deps["model"].name, "toolNames": tool_names})
                response = await self.call_llm(request, self.state.step)
                self.state.messages.append(response.message)  # 只有完整响应才入栈
                self.accumulate_usage(response.usage)
                self.emit_llm_response(response, self.state.step)

                # 终止型工具协议：registry 中声明 terminates 的工具被调用即终止——
                # 不执行真实工具、不回填 tool 消息、循环即止
                tcs = getattr(response.message, "tool_calls", None) or []
                terminate_call = None
                registry = self.deps["registry"]
                for tc in tcs:
                    name = tc.get("name") if isinstance(tc, dict) else getattr(tc, "name", None)
                    tool = registry.get(name)
                    if tool and getattr(tool, "terminates", False):
                        terminate_call = tc
                        break
                if terminate_call:
                    self.state.step += 1
                    self.ctx.step = self.state.step
                    self.emit({"type": "step_completed", "step": self.state.step})
                    await self.persist()
                    return await self.finish_result(text_content_of(response.message.content))

                acting = ExecutionOutcome([])
                if tcs:
                    acting = await self._execute_acting(tcs, self.ctx, self.state)
                    if acting.pending_calls:
                        return await self.pause_persist(acting.pending_calls)  # B 路线挂起

                self.state.step += 1
                self.ctx.step = self.state.step
                decision = await self.deps["strategy"].after_step(
                    self.sctx, StepOutcome(response=response, tool_results=acting.results if tcs else None)
                )
                self.emit({"type": "step_completed", "step": self.state.step})
                await self.persist()
                if decision.done:
                    return await self.finish_result(decision.output or "")
        except asyncio.CancelledError:
            raise  # 由 _run_task 统一转换为取消收场
        except Exception as e:  # noqa: BLE001
            return await self.fail_or_cancel(e)
        finally:
            if self._heartbeat_task:
                self._heartbeat_task.cancel()
            # 清理未决的进程内挂起（abort/异常/正常结束时不再等待）
            for _, w in list(self._suspend_waiters.items()):
                w["reject"](CancelledError(self.controller.abort_reason))
            self._suspend_waiters.clear()
            # 本次 run 的消息增量（含 user 输入；开头 system 滤除）：经 RunScope.messages 交收尾型中间件
            increment = self.state.messages[start_index:]
            if increment and getattr(increment[0], "role", None) == "system":
                increment = increment[1:]
            self._increment = increment
            self._close_queue()

    # ---------- B 路线收尾 / 终态 ----------

    async def pause_persist(self, pending_calls: list) -> AgentRunResult:
        """B 路线收尾：记录挂起批次 → 通知 Agent 级快照（供 resume_run 恢复重放）→ run 结束于 paused。"""
        self.state.status = "paused"
        self.state.pending = {"calls": pending_calls}
        on_pause = self.deps.get("onPauseSnapshot")
        if on_pause:
            on_pause({
                "runId": self.run_id,
                "init": self.init,
                "state": self.state,
                "pending": self.state.pending,
            })
        result = AgentRunResult(run_id=self.run_id, status="paused", steps=self.state.step)
        self._last_result = result
        await self.persist()
        self.emit({"type": "run_paused", "reason": "external", "pending": pending_calls})
        return result

    async def finish_result(self, output: str) -> AgentRunResult:
        self.state.status = "completed"
        result = AgentRunResult(
            run_id=self.run_id,
            status="completed",
            output=output,
            steps=self.state.step,
            usage=self._usage if self._usage.total_tokens else None,
        )
        # structuredOutput 由结构化输出中间件在 on_run 后段 patch 进结果（Runner 不感知 schema）
        for mw in self.middleware_chain:
            parsed = getattr(mw, "_parsed", None)
            if parsed is not None:
                result.structured_output = parsed
        self._last_result = result
        await self.persist()
        self.emit({
            "type": "run_completed",
            "output": output,
            "steps": self.state.step,
            "usage": self._usage if self._usage.total_tokens else None,
        })
        return result

    async def pause_result(self) -> AgentRunResult:
        self.state.status = "paused"
        result = AgentRunResult(run_id=self.run_id, status="paused", steps=self.state.step)
        self._last_result = result
        await self.persist()
        seed: Dict[str, Any] = {"type": "run_paused", "reason": "interrupted"}
        if self.state.pending:
            seed["pending"] = self.state.pending.get("calls")
        self.emit(seed)
        return result

    async def fail_or_cancel(self, e: Any) -> AgentRunResult:
        partial = self._last_assistant_text()
        if isinstance(e, CancelledError) or self.controller.signal.cancelled:
            self.state.status = "cancelled"
            err = e if isinstance(e, BaseException) else CancelledError(self.controller.abort_reason)
            result = AgentRunResult(
                run_id=self.run_id,
                status="cancelled",
                steps=self.state.step,
                error=err,
                partial_output=partial,
            )
            self._last_result = result
            await self.persist()
            self.emit({"type": "run_cancelled", "reason": str(e) if isinstance(e, BaseException) else self.controller.abort_reason})
            return result
        is_max = isinstance(e, MaxStepsError)
        self.state.status = "max_steps" if is_max else "failed"
        err = e if isinstance(e, BaseException) else SEError(str(e))
        result = AgentRunResult(
            run_id=self.run_id,
            status=self.state.status,
            error=err,
            steps=self.state.step,
            partial_output=partial,
        )
        self._last_result = result
        await self.persist()
        # 可序列化错误摘要：保留 ProtocolError 的 status/body，按状态码启发 retryable
        self.emit({"type": "run_failed", "error": to_error_summary(err)})
        return result

    # ---------- 持久化（store 未配置时为空操作） ----------

    async def persist(self) -> None:
        store = self.deps.get("store")
        if not store:
            return
        try:
            run: Dict[str, Any] = {
                "runId": self.run_id,
                "status": self.state.status,
                "step": self.state.step,
                "messages": self.state.messages,
                "data": self.state.data,
                "input": text_content_of(self.init.get("input")),
                "agentName": self.deps["config"].name,
                "depth": self.init.get("depth", 0),
                "updatedAt": _now_iso(),
            }
            if self.state.pending:
                run["pending"] = self.state.pending
            if self.init.get("parentRunId"):
                run["parentRunId"] = self.init["parentRunId"]
            if self._last_result and self._last_result.output:
                run["output"] = self._last_result.output
            if self._last_result and self._last_result.error:
                run["error"] = str(self._last_result.error)
            run_init = self._persisted_init()
            if run_init:
                run["init"] = run_init
            if self.resume_info and self.resume_info.get("resumedFrom"):
                run["resumedFrom"] = self.resume_info["resumedFrom"]
            await store.save({"sessionId": self.init.get("sessionId", "default"), "runs": {self.run_id: run}})
            # 恢复重放首次落盘成功后消费旧挂起记录（先写新后删旧，崩溃窗口内旧记录仍在）
            if self.resume_info and self.resume_info.get("resumedFrom") and not self._consumed_old_snapshot:
                await store.delete_run(self.init.get("sessionId", "default"), self.resume_info["resumedFrom"])
                self._consumed_old_snapshot = True
        except Exception as e:  # noqa: BLE001
            # 降级但必须可观测：warn 日志 + persistence_warning 类型化事件 + AgentRunResult.warnings
            error_text = str(e)
            self.warnings.append({
                "kind": "persistence",
                "message": "持久化失败（运行不受影响，但会话/运行记录未保存）",
                "error": error_text,
            })
            self.emit({"type": "persistence_warning", "phase": "persist", "error": error_text})
            logger = self.deps.get("logger")
            if logger:
                try:
                    logger.warn("持久化失败（不影响运行）", {"error": error_text})
                except Exception:  # noqa: BLE001
                    pass

    def _persisted_init(self) -> Optional[PersistedRunInit]:
        """可序列化 init 子集（跨进程恢复重建 EngineInit 用；context/vars 按 RunOptions 契约不落盘）。"""
        out = PersistedRunInit()
        for key in ("schema", "providerOptions", "streamOverride", "parallelOverride", "heartbeatOverride", "temperature", "maxTokens", "userId"):
            if self.init.get(key) is not None:
                out[key] = self.init[key]
        return out if out else None

    def _last_assistant_text(self) -> Optional[str]:
        """failed/cancelled 时已生成的正文：最后一条 assistant 消息文本（无则缺省）。"""
        for m in reversed(self.state.messages):
            if getattr(m, "role", None) == "assistant":
                text = text_content_of(getattr(m, "content", None))
                return text or None
        return None

    # ---------- LLM 调用（中间件链 + 流式累积） ----------

    async def call_llm(self, request: LLMRequest, step: int) -> LLMResponse:
        scope: Any = type("LLMScope", (), {})()
        scope.run = self.ctx
        scope.request = request
        scope.response = None
        scope.error = None

        async def dispatch(i: int, patch: Optional[dict] = None) -> None:
            if patch and patch.get("request") is not None:
                scope.request = patch["request"]
            if i >= len(self.llm_middlewares):
                scope.response = await self.raw_call(scope.request, step)
                return
            mw = self.llm_middlewares[i]

            async def next(next_patch: Optional[dict] = None) -> None:
                await dispatch(i + 1, next_patch)

            await mw(scope, next)

        await dispatch(0)
        if scope.response is None:
            raise SEError("middleware 链未产出 LLM 响应")
        return scope.response

    async def raw_call(self, request: LLMRequest, step: int) -> LLMResponse:
        model = self.deps["model"]
        stream_override = self.init.get("streamOverride")
        use_stream = (
            (stream_override if stream_override is not None else self.deps.get("stream", True))
            and getattr(model, "supports_stream", True)
        )
        if not use_stream:
            return await model.complete(request, {"signal": self.controller.signal})

        text = ""
        parts: list = []
        acc: dict = {}
        finish: FinishReason = "stop"
        usage = None
        saw_finish = False

        try:
            async for ev in model.stream(request, {"signal": self.controller.signal}):
                if self.controller.signal.cancelled:
                    raise CancelledError(self.controller.abort_reason)
                if ev.type == "text_delta":
                    text += ev.delta
                    self.emit({"type": "llm_text_delta", "step": step, "delta": ev.delta})
                elif ev.type == "reasoning_delta":
                    self.emit({"type": "llm_reasoning_delta", "step": step, "delta": ev.delta})
                elif ev.type == "tool_call_delta":
                    a = acc.setdefault(ev.index, {"id": "", "name": "", "arguments": ""})
                    if ev.id:
                        a["id"] = ev.id
                    if ev.name:
                        a["name"] = ev.name
                    a["arguments"] += ev.args_delta
                elif ev.type == "finish":
                    finish = ev.reason
                    if ev.usage:
                        usage = ev.usage
                    saw_finish = True
                elif ev.type == "content_part":
                    parts.append(ev.part)
                elif ev.type == "error":
                    err = ev.error
                    raise err if isinstance(err, BaseException) else SEError(str(err))
        except asyncio.CancelledError:
            if self.controller.signal.cancelled:
                raise CancelledError(self.controller.abort_reason)
            raise
        except Exception as e:  # noqa: BLE001
            if self.controller.signal.cancelled and is_abort_like(e):
                raise CancelledError(self.controller.abort_reason)
            raise

        tool_calls = sorted([{"id": v["id"], "name": v["name"], "arguments": v["arguments"]} for v in acc.values()], key=lambda x: x["id"])
        content: Any
        if parts:
            content = [{"type": "text", "text": text}, *parts] if text else parts
        else:
            content = text or None
        return LLMResponse(
            message=ChatMessage(role="assistant", content=content, tool_calls=tool_calls or None),
            finish_reason=finish,
            usage=usage,
        )

    # ---------- Acting ----------

    async def _execute_acting(self, calls: list, ctx: Any, state: Any) -> ExecutionOutcome:
        scope: Any = type("ActingScope", (), {})()
        scope.run = ctx
        scope.step = state.step
        scope.calls = list(calls)
        scope.results = None
        scope.error = None
        outcome = ExecutionOutcome([])

        async def dispatch(i: int, patch: Optional[dict] = None) -> None:
            nonlocal outcome
            if patch and patch.get("calls") is not None:
                scope.calls = patch["calls"]
            if i >= len(self.acting_middlewares):
                outcome = await self.executor.execute(scope.calls, ctx, state)
                scope.results = outcome.results
                return
            mw = self.acting_middlewares[i]

            async def next(next_patch: Optional[dict] = None) -> None:
                await dispatch(i + 1, next_patch)

            await mw(scope, next)

        await dispatch(0)
        return outcome

    # ---------- 其余 ----------

    def emit_llm_response(self, response: LLMResponse, step: int) -> None:
        seed: Dict[str, Any] = {"type": "llm_response", "step": step, "message": response.message, "finishReason": response.finish_reason}
        if response.usage:
            seed["usage"] = response.usage
        self.emit(seed)

    def accumulate_usage(self, u: Optional[TokenUsage]) -> None:
        if not u:
            return
        self._usage.prompt_tokens += u.prompt_tokens
        self._usage.completion_tokens += u.completion_tokens
        self._usage.total_tokens += u.total_tokens

    def apply_run_overrides(self, request: LLMRequest) -> LLMRequest:
        merged = dict(self.deps["config"].provider_options or {})
        merged.update(self.init.get("providerOptions") or {})
        if merged:
            request.provider_options = {**(request.provider_options or {}), **merged}
        if self.init.get("temperature") is not None:
            request.temperature = self.init["temperature"]
        if self.init.get("maxTokens") is not None:
            request.max_tokens = self.init["maxTokens"]
        return request


# ---------- 事件序列化 / 复原 ----------


def _event_to_dict(ev: SEEvent) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "ts": ev.ts,
        "runId": ev.run_id,
        "agentName": ev.agent_name,
        "sessionId": ev.session_id,
        "seq": ev.seq,
        "type": ev.type,
    }
    if ev.parent_run_id:
        out["parentRunId"] = ev.parent_run_id
    for key, value in vars(ev).items():
        if key in ("ts", "run_id", "parent_run_id", "agent_name", "session_id", "type", "seq"):
            continue
        # snake_case 属性 → camelCase 线上格式（对齐 TS JSON 形态）
        out[_to_camel(key)] = _jsonify(value)
    return out


def _to_camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.capitalize() for w in rest)


def _revive_event(raw: Dict[str, Any]) -> SEEvent:
    """磁盘日志里的事件是 JSON 序列化的普通对象——经 to_event 复原为真正的类实例。"""
    base = SEEventBase(
        ts=raw.get("ts", 0.0),
        run_id=raw.get("runId", ""),
        parent_run_id=raw.get("parentRunId"),
        agent_name=raw.get("agentName", ""),
        session_id=raw.get("sessionId", ""),
    )
    seed = {k: v for k, v in raw.items() if k not in _BASE_KEYS}
    seed["type"] = raw.get("type")
    # 已知 pydantic 字段复原为模型
    if isinstance(seed.get("message"), dict):
        seed["message"] = ChatMessage.model_validate(seed["message"])
    if isinstance(seed.get("call"), dict):
        from ..core.types.llm import ToolCall

        seed["call"] = ToolCall.model_validate(seed["call"])
    if isinstance(seed.get("calls"), list):
        from ..core.types.llm import ToolCall

        seed["calls"] = [ToolCall.model_validate(c) if isinstance(c, dict) else c for c in seed["calls"]]
    revived = to_event(base, seed)
    revived.seq = raw.get("seq")
    return revived


# ---------- 辅助 ----------


async def _wait_or_cancel(fut: asyncio.Future, signal: Any) -> Any:
    """等待挂起投递；外部取消（abort）时立即以 CancelledError 失败。"""
    if signal.cancelled:
        raise CancelledError(signal.reason or "运行已取消")
    wait_cancel = asyncio.create_task(_poll_cancel(signal))
    wait_fut = asyncio.create_task(_shield_await(fut))
    try:
        done, _ = await asyncio.wait({wait_cancel, wait_fut}, return_when=asyncio.FIRST_COMPLETED)
        if wait_cancel in done:
            raise CancelledError(signal.reason or "运行已取消")
        return wait_fut.result()
    finally:
        wait_cancel.cancel()
        if not wait_fut.done():
            wait_fut.cancel()


async def _shield_await(fut: asyncio.Future) -> Any:
    return await fut


async def _poll_cancel(signal: Any) -> None:
    while not signal.cancelled:
        await asyncio.sleep(0.05)
    raise CancelledError(signal.reason or "运行已取消")


def _extract_input(input: Any) -> str:
    if input is None:
        return ""
    if isinstance(input, str):
        return input
    return text_content_of(input)


def _inject_to_content(content: Any) -> Any:
    if isinstance(content, str):
        return content
    return content


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"
