"""SEAgent 公共入口（对齐 TS src/runtime/agent.ts）。

一切皆中间件：内置扩展与用户扩展统一放进 config.middleware 显式挂载
（记忆/技能/后台任务/todo/知识库/护栏/压缩/重试都是 XxxMiddleware(...)）。
后台执行器接线：构造期从 middleware 里发现 BackgroundTaskMiddleware 实例
（未挂载 = 后台能力关闭，工具的 background 声明被无视）。
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from ..core.errors import SEError
from ..core.types.run import AgentConfig, RunInput, RunOptions
from ..observability.logger import ConsoleLogger
from ..tools.registry import ToolRegistryImpl
from .runner import DEFAULT_EVENT_SPILL_DIR, DEFAULT_HEARTBEAT_SEC, RunEngine


class SEAgent:
    """Agent 公共入口：Config → 装配 → run。"""

    def __init__(self, config: AgentConfig) -> None:
        self.name = config.name
        self.config = config
        self._registry = ToolRegistryImpl()
        # 后台任务中间件实例（构造期从 config.middleware 发现；未挂载则后台能力关闭）
        self._bg: Optional[Any] = None
        # B 路线挂起快照（按 sessionId 暂存，供 resume_run 恢复重放；配置 store 后同状态落盘，跨进程可恢复）
        self._suspended_runs: Dict[str, Any] = {}
        # 同会话串行排队尾指针（serialize_same_session 开启时生效；按 sessionId 隔离）
        self._session_queues: Dict[str, Any] = {}

        middleware = list(config.middleware or [])
        # skills 配置糖：等价于显式挂 SkillMiddleware(skills)（自动注册 load_skill + 注入技能指南）
        if getattr(config, "skills", None):
            from ..middleware.skill_middleware import SkillMiddleware
            if not any(isinstance(m, SkillMiddleware) for m in middleware):
                middleware.insert(0, SkillMiddleware(list(config.skills)))
        from ..middleware.background_task_middleware import BackgroundTaskMiddleware

        self._bg = next((m for m in middleware if isinstance(m, BackgroundTaskMiddleware)), None)

        # 工具注册：agent 级 tools + 各中间件自带 tools
        for t in config.tools or []:
            self._registry.register(t)
        for m in middleware:
            for t in getattr(m, "tools", None) or []:
                name = t.get("name") if isinstance(t, dict) else t.name
                if not self._registry.has(name):
                    self._registry.register(t)

        logger = config.logger or ConsoleLogger()
        strategy_config = config.strategy
        if strategy_config is None:
            strategy = self._default_strategy(config)
        elif callable(strategy_config):
            strategy = strategy_config(config)
        else:
            strategy = strategy_config

        spill = config.event_spill_dir
        spill_dir = None if spill is None else (DEFAULT_EVENT_SPILL_DIR if spill == "default" else spill)

        self._deps: Dict[str, Any] = {
            "config": config,
            "model": config.model,
            "strategy": strategy,
            "registry": self._registry,
            "middleware": middleware,
            "logger": logger,
            "eventBus": config.event_bus,
            "store": config.store,
            "maxSteps": config.max_steps or 10,
            "stream": config.stream if config.stream is not None else True,
            "onMaxSteps": config.on_max_steps or "fail",
            "parallelToolCalls": config.parallel_tool_calls or False,
            "backgroundTasks": self._bg.manager if self._bg else None,
            "backgroundEnabled": bool(self._bg),
            "backgroundThresholdMs": getattr(self._bg, "threshold_ms", None) or 2000,
            "onPauseSnapshot": lambda snap: self._suspended_runs.update({snap["init"].get("sessionId", "default"): snap}),
            "heartbeatInterval": config.heartbeat_interval or DEFAULT_HEARTBEAT_SEC,
            "maxBuffered": config.max_buffered if config.max_buffered is not None else 2000,
            "eventSpillDir": spill_dir,
            "workspace": getattr(config, "workspace", None),
        }

    @property
    def commands(self) -> Dict[str, Any]:
        """斜杠命令目录（前端选择器数据源；run 外可探测，等价 discover_commands(self)）。"""
        from ..commands import discover_commands

        return discover_commands(list(self._deps["middleware"]))

    @staticmethod
    def _default_strategy(config: AgentConfig) -> Any:
        from .strategies.react_strategy import ReActStrategy

        return ReActStrategy(config)

    # ---------- 工具注册 ----------

    def register_tool(self, tool: Any, bg_enabled: Optional[bool] = None) -> None:
        """注册工具；挂载 BackgroundTaskMiddleware 后，background 工具自动配套注入 task_status / task_wait。"""
        self._registry.register(tool)
        enable = bool(self._bg) if bg_enabled is None else bg_enabled
        if enable and getattr(tool, "background", False) and not self._registry.has("task_status"):
            from ..tools.task_tools import create_task_tools

            for t in create_task_tools(self._bg.manager):
                self._registry.register(t)

    @property
    def tools(self) -> Any:
        return self._registry

    # ---------- 后台任务观测/控制（给 UI 使用，不经过模型；挂载 BackgroundTaskMiddleware 后可用） ----------

    def list_background_tasks(self):
        return self._bg.manager.list() if self._bg else []

    def cancel_background_task(self, task_id: str, reason: Optional[str] = None) -> bool:
        return self._bg.manager.cancel(task_id, reason) if self._bg else False

    # ---------- run ----------

    def run(self, input: RunInput, opts: Optional[RunOptions] = None) -> Any:
        if opts is None:
            opts = RunOptions()
        elif isinstance(opts, dict):
            opts = RunOptions(**opts)
        session_id = opts.session_id or "sess-" + _rand_id()
        start_gate = self._session_queues.get(session_id) if self.config.serialize_same_session else None
        init: Dict[str, Any] = {
            "input": input,
            "sessionId": session_id,
            "depth": opts.depth or 0,
            "streamOverride": opts.stream,
            "vars": opts.vars,
            "commands": opts.commands,
            "context": opts.context,
            "schema": opts.schema,
            "parallelOverride": opts.parallel_tool_calls,
            "providerOptions": opts.provider_options,
            "temperature": opts.temperature,
            "maxTokens": opts.max_tokens,
            "heartbeatOverride": opts.heartbeat_interval,
            "userId": opts.user_id,
        }
        if opts.parent_run_id:
            init["parentRunId"] = opts.parent_run_id
        if opts.workspace is not None:
            init["workspace"] = opts.workspace
        if opts.signal is not None:
            init["externalSignal"] = opts.signal
        if start_gate is not None:
            init["startGate"] = start_gate
        engine = RunEngine(self._deps, init)
        if start_gate is not None:
            # 排队尾指针：本 run 完整收尾（含中间件洋葱）后才放行下一个同会话 run
            self._session_queues[session_id] = _gate_after(engine.promise)
        return engine.to_agent_run()

    # ---------- B 路线恢复 ----------

    def resume_run(
        self,
        session_id: str,
        resume_data: Optional[Dict[str, Any]] = None,
        opts: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """重建挂起的 run 并重放挂起批次（挂起点的 ctx.suspend 直接返回恢复数据）。

        - 快照来源：优先 Agent 实例内存；miss 且配置了 store 时从 store 加载（引擎启动前加载，
          取该会话最新的 paused 记录重建快照）——进程重启后用同一 store 新建 Agent 即可跨进程恢复
        - resume_data：以挂起点 ID（工具场景即 call_id）为键的外部数据
        - opts.context：RunOptions.context 不随会话持久化，跨进程恢复时需重传（重传值优先）
        - 返回新的事件流句柄（新 runId，以 run_resumed 事件开场）；旧挂起记录随恢复消费删除
        """
        opts = opts or {}
        snap = self._suspended_runs.get(session_id)
        if snap:
            self._suspended_runs.pop(session_id)
            init = dict(snap["init"])
            init.pop("externalSignal", None)
            init["resume"] = {
                "state": snap["state"],
                "pending": snap["pending"],
                "resumeData": resume_data or {},
                "resumedFrom": snap["runId"],
            }
            if opts.get("context") is not None:
                init["context"] = opts["context"]
            engine = RunEngine(self._deps, init)
            return engine.to_agent_run()
        if not self._deps.get("store"):
            raise SEError(f"会话 {session_id} 没有可恢复的挂起 run")
        # 跨进程路线：快照在引擎启动前从 store 加载
        init = {
            "input": "",
            "sessionId": session_id,
            "depth": 0,
            "resume": {
                "load": lambda: load_suspended_from_store(self._deps["store"], session_id),
                "resumeData": resume_data or {},
            },
        }
        if opts.get("context") is not None:
            init["context"] = opts["context"]
        engine = RunEngine(self._deps, init)
        return engine.to_agent_run()


async def load_suspended_from_store(store: Any, session_id: str) -> Dict[str, Any]:
    """跨进程恢复：从 store 取该会话最新的 paused 挂起记录（含 pending 批次），重建快照。"""
    session = await store.load(session_id)
    records = list((session or {}).get("runs", {}).values())
    paused = [
        r for r in records
        if r.get("status") == "paused" and (r.get("pending") or {}).get("calls")
    ]
    paused.sort(key=lambda r: r.get("updatedAt") or "", reverse=True)
    if not paused:
        raise SEError(f"会话 {session_id} 没有可恢复的挂起 run")
    record = paused[0]
    run_init = record.get("init") or {}
    return {
        "runId": record.get("runId"),
        "init": {
            "input": record.get("input", ""),
            "sessionId": session_id,
            "depth": record.get("depth", 0),
            **({"parentRunId": record["parentRunId"]} if record.get("parentRunId") else {}),
            **({k: run_init[k] for k in ("schema", "providerOptions", "streamOverride", "parallelOverride", "heartbeatOverride", "temperature", "maxTokens", "userId") if run_init.get(k) is not None}),
        },
        "state": {
            "status": "running",
            "messages": record.get("messages", []),
            "step": record.get("step", 0),
            "data": record.get("data") or {},
            "pending": record.get("pending"),
        },
        "pending": record.get("pending"),
    }


async def _gate_after(task: Any) -> None:
    """排队尾指针：吞掉结果/异常，只作为下一 run 的启动闸门。"""
    try:
        await task
    except Exception:  # noqa: BLE001
        pass


def _rand_id() -> str:
    return uuid.uuid4().hex[:12]
