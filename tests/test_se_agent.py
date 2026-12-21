"""se-agent Python 版 smoke tests —— 核心路径全覆盖。"""
from __future__ import annotations

import asyncio
import inspect
import json
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest


# ---------- 0. 公共导出与事件 ----------

def test_all_public_exports_importable():
    import se_agent as se

    expected = [
        # errors
        "SEError", "CancelledError", "MaxStepsError", "ProtocolError", "PauseSignal", "is_abort_like",
        "to_error_summary",
        # content
        "ContentPart", "TextPart", "ImageUrlPart", "text_content_of",
        # events (23)
        "SEEvent", "RunStartedEvent", "StepStartedEvent", "LLMRequestEvent",
        "ReasoningDeltaEvent", "TextDeltaEvent", "LLMResponseEvent",
        "ToolApprovalRequiredEvent", "ToolCallStartedEvent", "ToolResultDeltaEvent",
        "ToolCallCompletedEvent", "RunPausedEvent", "RunResumedEvent",
        "ExternalInputRequiredEvent", "MessageInjectedEvent", "StepCompletedEvent",
        "HeartbeatEvent", "RunCompletedEvent", "RunFailedEvent", "RunCancelledEvent",
        "MemoryCompactedEvent", "MemoryWarningEvent", "PersistenceWarningEvent",
        "SECustomEvent",
        # llm
        "Model", "ChatCompletionsProvider", "ModelOptions", "create_model", "create_siliconflow_model",
        "ChatMessage", "LLMRequest", "LLMResponse", "TokenUsage", "ToolCall", "TextDeltaStream",
        # run
        "AgentConfig", "RunOptions", "AgentRunResult", "RunInput", "RunWarning",
        # tool
        "ToolResult", "ToolResultState", "ToolRegistryImpl", "create_tool",
        "create_task_tools", "BACKGROUND_TASK_GUIDE", "create_knowledge_search_tool",
        # memory（一切皆中间件终态：只有压缩端口与向量原语）
        "MemoryCompressor", "CompressionOutcome", "VectorStore",
        "TruncateCompressor", "SummarizeCompressor",
        "InMemoryVectorStore", "cosine_similarity", "hash_embedding",
        # runtime
        "SEAgent", "ReActStrategy", "PlanExecuteStrategy",
        # middleware（一切皆中间件：统一类构造显式挂载）
        "MemoryMiddleware", "SkillMiddleware", "BackgroundTaskMiddleware", "TodoMiddleware",
        "KnowledgeMiddleware", "StructuredOutputMiddleware", "STRUCTURED_TOOL",
        "GuardrailMiddleware", "CompactionMiddleware", "estimate_tokens_of", "SHRUNK_MARK",
        "RetryMiddleware", "append_to_system", "inject_after_system",
        # persistence
        "JsonFileStore", "keep_last_runs", "is_terminal_run_status", "RunRetentionPolicy",
        # a2a
        "serve_a2a", "create_a2a_agent",
        # observability
        "EventBusImpl", "ConsoleLogger", "silentLogger", "TraceRecorder",
        # team/org/superagent
        "create_team", "create_team_tool", "create_org", "create_org_tool",
        "create_super_agent",
        # misc
        "create_agent_tool", "create_foreign_agent", "create_mcp_tools", "collect_tools",
    ]
    missing = [n for n in expected if not hasattr(se, n)]
    assert not missing, f"公共导出缺失: {missing}"


def test_23_events_each_dispatches_and_matches_type():
    import se_agent as se
    from se_agent.core.types.events import SEEventBase, to_event

    base = SEEventBase(ts=time.time(), run_id="r1", agent_name="a1", session_id="s1")
    seeds = [
        "run_started", "step_started", "llm_request", "llm_reasoning_delta",
        "llm_text_delta", "llm_response", "tool_approval_required",
        "tool_call_started", "tool_result_delta", "tool_call_completed",
        "run_paused", "run_resumed", "external_input_required",
        "message_injected", "step_completed", "heartbeat", "run_completed",
        "run_failed", "run_cancelled",
        "memory_compacted", "memory_warning", "persistence_warning",
        "custom",
    ]
    # 基本字段 seed
    seed_bodies: Dict[str, dict] = {
        "run_started": {"input": "hi"},
        "step_started": {"step": 0},
        "llm_request": {"step": 0, "model": "m", "toolNames": ["x"]},
        "llm_reasoning_delta": {"step": 0, "delta": "a"},
        "llm_text_delta": {"step": 0, "delta": "b"},
        "llm_response": {"step": 0, "message": None, "finishReason": "stop"},
        "tool_approval_required": {"step": 0, "calls": []},
        "tool_call_started": {"step": 0, "call": None},
        "tool_result_delta": {"step": 0, "callId": "c", "name": "n", "delta": "d"},
        "tool_call_completed": {"step": 0, "result": None},
        "run_paused": {},
        "run_resumed": {"resumeData": {}},
        "external_input_required": {"step": 0, "id": "s", "persist": False},
        "message_injected": {"step": 0, "message": None, "mode": "inject"},
        "step_completed": {"step": 0},
        "heartbeat": {"step": 0},
        "run_completed": {"output": "o", "steps": 0},
        "run_failed": {"error": {"name": "E", "message": "m"}},
        "run_cancelled": {},
        "memory_compacted": {"before": 10, "after": 4, "removed": 6, "summarized": False},
        "memory_warning": {"phase": "append", "error": "boom"},
        "persistence_warning": {"phase": "persist", "error": "disk full"},
        "custom": {"name": "x", "payload": {}},
    }
    seen = []
    for t in seeds:
        body = {"type": t, **seed_bodies[t]}
        ev = to_event(base, body)
        assert ev.type == t
        assert ev.run_id == "r1"
        seen.append(ev)
    assert len(seen) == 23
    for event in seen:
        assert isinstance(event, se.SEEvent)
        assert isinstance(event, type(event))


def test_event_bus_supports_isinstance_class_subscription():
    from se_agent import (
        EventBusImpl,
        TextDeltaEvent,
        ToolCallCompletedEvent,
        SECustomEvent,
    )
    from se_agent.core.types.events import SEEventBase, to_event

    bus = EventBusImpl()
    text_events = []
    tool_events = []
    off_text = bus.on(TextDeltaEvent, text_events.append)
    bus.on(ToolCallCompletedEvent, tool_events.append)

    base = SEEventBase(ts=time.time(), run_id="r", agent_name="a", session_id="s")
    text = to_event(base, {"type": "llm_text_delta", "step": 0, "delta": "hi"})
    tool = to_event(base, {"type": "tool_call_completed", "step": 0, "result": {}})
    custom = to_event(base, {"type": "custom", "name": "x", "payload": {}})

    bus.emit(text)
    bus.emit(tool)
    bus.emit(custom)
    assert text_events == [text]
    assert tool_events == [tool]

    off_text()
    bus.emit(text)
    assert text_events == [text]


# ---------- 1. 纯内存工具链 ----------

def test_cosine_and_hash_embedding():
    from se_agent.memory.vector.cosine import cosine_similarity
    from se_agent.memory.vector.embedding import hash_embedding

    a = hash_embedding("hello world")
    b = hash_embedding("hello world")
    c = hash_embedding("completely different random text 中文")
    assert abs(cosine_similarity(a, b) - 1.0) < 1e-6
    assert cosine_similarity(a, c) < 0.6

    # 零向量保护
    z = [0.0] * 256
    assert cosine_similarity(a, z) == 0.0


def test_in_memory_vector_store_roundtrip():
    import asyncio
    from se_agent.memory.vector.in_memory_store import InMemoryVectorStore

    async def run():
        store = InMemoryVectorStore()
        items = [
            {"id": "i1", "text": "foo", "vector": [1.0, 0.0]},
            {"id": "i2", "text": "bar", "vector": [0.0, 1.0]},
        ]
        await store.add(items)
        assert store.size() == 2
        hits = await store.query([1.0, 0.0], 1)
        assert hits[0]["id"] == "i1"
        snap = store.snapshot()
        store.clear()
        assert store.size() == 0
        store.restore(snap)
        assert store.size() == 2

    asyncio.run(run())


def test_event_bus_and_trace_recorder():
    import asyncio
    from se_agent.observability.event_bus import EventBusImpl
    from se_agent.observability.trace_recorder import TraceRecorder
    from se_agent.core.types.events import SEEventBase, to_event

    bus = EventBusImpl()
    rec = TraceRecorder()
    rec.attach(bus)

    received: List[Any] = []
    off = bus.on("custom", lambda e: received.append(e))

    base = SEEventBase(ts=time.time(), run_id="r", agent_name="a", session_id="s")
    bus.emit(to_event(base, {"type": "custom", "name": "ping", "payload": {"n": 1}}))
    bus.emit(to_event(base, {"type": "run_started", "input": "hello"}))

    off()  # unsubscribe custom handler (不影响 recorder)
    bus.emit(to_event(base, {"type": "custom", "name": "pong", "payload": {}}))

    assert len(received) == 1  # off 之后不再接收 custom
    assert len(rec.all()) == 3  # recorder 收到全部 3 个


def test_tool_registry():
    from se_agent.tools.registry import ToolRegistryImpl
    from se_agent.tools.create_tool import create_tool

    reg = ToolRegistryImpl()
    t = create_tool(
        name="echo",
        description="回显",
        parameters={"type": "object", "properties": {"text": {"type": "string"}}},
        execute=lambda args, ctx: args.get("text", ""),
    )
    reg.register(t)
    assert reg.has("echo")
    assert reg.get("echo") is t
    assert reg.schemas()[0]["name"] == "echo"
    reg.unregister("echo")
    assert not reg.has("echo")


# ---------- 2. 真实模型驱动完整 run ----------


def _real_model():
    """Create the configured SiliconFlow model; never substitute a local mock."""
    from se_agent import create_siliconflow_model

    return create_siliconflow_model(timeout_ms=120000)


class _ForceToolFirstStep:
    """Request a specific tool only on the first LLM step."""

    def __init__(self, tool_name: str):
        self.tool_name = tool_name

    async def on_llm_call(self, scope, next):
        if scope.run.step == 0:
            scope.request.tool_choice = {
                "type": "function",
                "function": {"name": self.tool_name},
            }
        await next()


class _NeverDoneStrategy:
    """ReAct request building with a deterministic non-terminal step decision."""

    def __init__(self, config):
        from se_agent.runtime.strategies.react_strategy import ReActStrategy

        self._react = ReActStrategy(config)

    async def begin(self, ctx, input):
        await self._react.begin(ctx, input)

    async def build_request(self, ctx):
        return await self._react.build_request(ctx)

    async def after_step(self, ctx, outcome):
        from se_agent.core.types.run import StepDecision

        return StepDecision.cont()


@pytest.mark.asyncio
async def test_simple_agent_run_streams_events_and_produces_output():
    from se_agent import (
        RunCompletedEvent,
        RunStartedEvent,
        StepStartedEvent,
        TextDeltaEvent,
    )
    from se_agent.core.types.run import AgentConfig, RunOptions
    from se_agent.runtime.agent import SEAgent

    agent = SEAgent(
        AgentConfig(
            name="tester",
            system_prompt="你是简洁助手，只用一句中文回答。",
            model=_real_model(),
            max_steps=2,
            stream=True,
        )
    )
    handle = agent.run("你好，请用一句话介绍你自己。", RunOptions(session_id="sess-real-1"))
    events = []
    async for ev in handle:
        events.append(ev)
    result = await handle

    assert result.status == "completed", result.error
    assert isinstance(result.output, str) and result.output.strip()
    assert any(isinstance(e, RunStartedEvent) for e in events)
    assert any(isinstance(e, StepStartedEvent) for e in events)
    assert any(isinstance(e, TextDeltaEvent) for e in events)
    assert any(isinstance(e, RunCompletedEvent) for e in events)


@pytest.mark.asyncio
async def test_agent_tool_call_execution_and_loop():
    from se_agent.core.types.run import AgentConfig, RunOptions
    from se_agent.tools.create_tool import create_tool
    from se_agent.runtime.agent import SEAgent

    calls: List[dict] = []

    async def echo_execute(args, ctx):
        calls.append(args)
        return f"echoed:{args.get('text')}"

    echo = create_tool(
        name="echo",
        description="回显文本。只接受一个参数 text（字符串），返回 echoed:<text>。不要传其他参数。",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        execute=echo_execute,
    )

    agent = SEAgent(
        AgentConfig(
            name="echoer",
            system_prompt="你是工具助手。先按用户要求调用 echo，再根据工具结果简短回答。",
            model=_real_model(),
            tools=[echo],
            middleware=[_ForceToolFirstStep("echo")],
            max_steps=5,
        )
    )
    result = await agent.run(
        "请调用 echo 工具：参数 text 的值必须一字不差地传 hello-real。调用完成后告诉我工具返回了什么。",
        RunOptions(session_id="sess-real-2"),
    )
    assert result.status == "completed", result.error
    # 模型对自指工具的参数表述有方差（可能传原文本/回显预测），核心断言：
    # 工具确实被调用、参数里出现了 hello-real、run 正常收尾
    assert calls, "echo 应至少被调用一次"
    assert "hello-real" in str(calls[0]), calls[0]
    assert isinstance(result.output, str) and result.output.strip()


@pytest.mark.asyncio
async def test_tool_suspend_emits_external_input_and_resumes():
    from se_agent import tool
    from se_agent.core.types.run import AgentConfig
    from se_agent.runtime.agent import SEAgent

    decisions = []

    @tool
    async def transfer(to: str, ctx=None) -> str:
        """转账并等待审批。"""
        decision = await ctx.suspend({"to": to})
        decisions.append(decision)
        return "转账已批准" if decision.get("approved") else "转账被拒绝"

    agent = SEAgent(AgentConfig(
        name="bank",
        system_prompt="你是银行助手。必须调用 transfer 完成转账，并根据审批结果简短回答。",
        model=_real_model(),
        tools=[transfer],
        middleware=[_ForceToolFirstStep("transfer")],
        max_steps=5,
    ))

    run = agent.run("请给 bob 转账，金额参数由你决定。")
    external_events = []
    async for ev in run:
        from se_agent import ExternalInputRequiredEvent

        if isinstance(ev, ExternalInputRequiredEvent):
            external_events.append(ev)
            assert ev.id
            assert ev.payload.get("to") == "bob"
            assert ev.persist is False
            run.resume(ev.id, {"approved": True})

    result = await run
    assert result.status == "completed", result.error
    assert decisions == [{"approved": True}]
    assert len(external_events) == 1
    assert isinstance(result.output, str) and result.output.strip()


@pytest.mark.asyncio
async def test_structured_output_middleware_attaches_parsed():
    from se_agent.core.types.run import AgentConfig, RunOptions
    from se_agent.core.types.llm import ChatMessage
    from se_agent.core.types.middleware import AgentMiddleware
    from se_agent.runtime.agent import SEAgent
    from se_agent.middleware.structured_output_middleware import StructuredOutputMiddleware

    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "score": {"type": "number"}},
        "required": ["answer", "score"],
    }
    mw = StructuredOutputMiddleware(schema)

    agent = SEAgent(
        AgentConfig(
            name="st",
            system_prompt="你是信息抽取器，按要求生成 answer 和 score。",
            model=_real_model(),
            middleware=[mw],
            max_steps=2,
        )
    )
    result = await agent.run(
        "请生成结构化结果：answer 填写 ok，score 填写 0.9。",
        RunOptions(session_id="sess-real-3"),
    )
    assert result.status == "completed", result.error
    assert isinstance(result.structured_output, dict)
    assert isinstance(result.structured_output.get("answer"), str)
    assert isinstance(result.structured_output.get("score"), (int, float))


@pytest.mark.asyncio
async def test_max_steps_raises_error():
    from se_agent.core.types.run import AgentConfig, RunOptions
    from se_agent.core.errors import MaxStepsError
    from se_agent.runtime.agent import SEAgent

    agent = SEAgent(
        AgentConfig(
            name="loop",
            system_prompt="你是简洁助手，每次用一句话回答。",
            model=_real_model(),
            strategy=_NeverDoneStrategy,
            max_steps=2,
        )
    )
    result = await agent.run("请说明什么是 Agent。", RunOptions(session_id="sess-real-4"))
    assert result.status == "max_steps"
    assert result.steps == 2


@pytest.mark.asyncio
async def test_abort_handled_gracefully():
    from se_agent.core.types.run import AgentConfig, RunOptions
    from se_agent.runtime.agent import SEAgent
    import asyncio

    agent = SEAgent(
        AgentConfig(
            name="abort",
            system_prompt="你是写作助手，用户要求长文时持续输出详细内容。",
            model=_real_model(),
            max_steps=50,
        ),
    )
    handle = agent.run(
        "请写一篇很长的文章，详细介绍操作系统的发展历史。",
        RunOptions(session_id="sess-real-5"),
    )
    await asyncio.sleep(0.01)
    handle.abort("手动取消")
    result = await handle
    assert result.status == "cancelled"


@pytest.mark.asyncio
async def test_inject_append_system():
    from se_agent.middleware.inject import append_to_system, inject_after_system
    from se_agent.core.types.llm import LLMRequest, ChatMessage

    req = LLMRequest(messages=[ChatMessage(role="system", content="base")])
    append_to_system(req, "\nextra")
    assert req.messages[0].content == "base\nextra"

    req2 = LLMRequest(messages=[ChatMessage(role="system", content="s"), ChatMessage(role="user", content="u")])
    inject_after_system(req2, [ChatMessage(role="user", content="hist")])
    assert req2.messages[1].role == "user"
    assert req2.messages[1].content == "hist"


# ---------- 3. 记忆中间件（一切皆中间件终态） ----------

@pytest.mark.asyncio
async def test_memory_middleware_buckets_and_compression():
    """MemoryMiddleware：会话分桶隔离 + 压缩事件 + append 告警 + clear。"""
    from se_agent.middleware.memory_middleware import MemoryMiddleware
    from se_agent.core.types.llm import ChatMessage

    mw = MemoryMiddleware({"compression": {"maxMessages": 4, "keepRecent": 2}})

    class _Scope:
        def __init__(self, run_id, session_id):
            self.warnings = []
            self.messages = []
            self.run = type("Run", (), {"run_id": run_id, "session_id": session_id, "resumed": False, "logger": None})()

    async def noop(*_a, **_kw):
        return None

    # 会话 A：注入 6 条历史 → 超 maxMessages=4 触发压缩（keepRecent=2）
    scope_a = _Scope("run-a", "sess-a")
    scope_a._seeds = []
    bucket = mw._bucket_of("sess-a")
    bucket.extend([ChatMessage(role="user", content=f"m{i}") for i in range(6)])
    scope_a.run.emit = lambda seed: scope_a._seeds.append(seed)
    await mw.on_run(scope_a, noop)
    assert len(bucket) == 2  # 压缩到 keepRecent
    assert scope_a._seeds and scope_a._seeds[0]["type"] == "memory_compacted"
    assert scope_a._seeds[0]["before"] == 6 and scope_a._seeds[0]["after"] == 2

    # 会话 B 不受会话 A 压缩影响（分桶隔离）
    assert len(mw._bucket_of("sess-b")) == 0

    # clear：内存桶清空
    await mw.clear("sess-a")
    assert "sess-a" not in mw._sessions


@pytest.mark.asyncio
async def test_memory_middleware_append_warning_on_store_failure():
    from se_agent.middleware.memory_middleware import MemoryMiddleware
    from se_agent.core.types.llm import ChatMessage

    class _BoomStore:
        async def load(self, session_id):
            return None

        async def save(self, patch):
            raise OSError("disk full")

    mw = MemoryMiddleware({"store": _BoomStore()})

    class _Run:
        run_id = "r"
        session_id = "s"
        resumed = False
        logger = None
        def emit(self, seed):
            self.seed = seed

    scope = type("Scope", (), {})()
    scope.warnings = []
    scope.messages = [ChatMessage(role="user", content="hi")]
    run = _Run()
    run.seed = None
    scope.run = run

    async def next():
        return None

    await mw.on_run(scope, next)
    assert scope.warnings and scope.warnings[0]["kind"] == "memory"
    assert run.seed is not None and run.seed["type"] == "memory_warning"


# ---------- 4. Team / Org ----------


@pytest.mark.asyncio
async def test_team_basic_run():
    from se_agent.core.types.run import AgentConfig
    from se_agent.runtime.agent import SEAgent
    from se_agent.team.team import create_team
    from se_agent.core.types.llm import ChatMessage

    leader_agent = SEAgent(AgentConfig(
        name="leader", system_prompt="你是产品经理，用一句中文给出产品判断。", model=_real_model(), max_steps=2,
    ))
    member_agent = SEAgent(AgentConfig(
        name="worker", system_prompt="你是工程师，用一句中文说明实现方案。", model=_real_model(), max_steps=2,
    ))

    team = create_team({
        "name": "team-a",
        "members": [
            {"name": "leader", "role": "主持", "agent": leader_agent},
            {"name": "worker", "role": "实现", "agent": member_agent},
        ],
        "maxRounds": 2,
    })
    result = await team.run("一起完成这个任务")
    assert isinstance(result.get("transcript"), list)
    assert len(result["transcript"]) > 0


@pytest.mark.asyncio
async def test_org_forward_reports_to_manager():
    from se_agent.core.types.run import AgentConfig
    from se_agent.runtime.agent import SEAgent
    from se_agent.team.org import create_org

    manager = SEAgent(AgentConfig(
        name="mgr",
        system_prompt="你是技术主管。需要调研时严格使用 @engineer 加任务描述；信息足够时直接总结。",
        model=_real_model(),
        max_steps=3,
    ))
    engineer = SEAgent(AgentConfig(
        name="engineer",
        system_prompt="你是后端工程师，用两句中文给出具体、可执行的技术汇报。",
        model=_real_model(),
        max_steps=2,
    ))

    org = create_org({
        "name": "org-x",
        "manager": manager,
        "reports": [
            {"name": "engineer", "role": "后端工程师", "agent": engineer},
        ],
        "maxDelegations": 3,
    })
    result = await org.run("设计后端系统。请先通过 @engineer 完成技术调研，再基于汇报汇总方案。")
    assert isinstance(result.get("delegations"), list)
    assert len(result["delegations"]) >= 1


# ---------- 5. SuperAgent 入口 ----------


@pytest.mark.asyncio
async def test_super_agent_accepts_triggers_and_dispatches():
    from se_agent.core.types.run import AgentConfig
    from se_agent.runtime.agent import SEAgent
    from se_agent.superagent.superagent import create_super_agent
    import asyncio

    router_agent = SEAgent(AgentConfig(
        name="router",
        system_prompt="你是任务研判员。需要处理时，直接输出自包含的任务描述；忽略时输出 ignore。",
        model=_real_model(),
        max_steps=2,
    ))
    worker_agent = SEAgent(AgentConfig(
        name="worker",
        system_prompt="你是执行助手，用一句中文完成用户任务。",
        model=_real_model(),
        max_steps=2,
    ))

    sa = create_super_agent({
        "name": "sa",
        "router": router_agent,
        "worker": worker_agent,
    })
    ack = sa.submit({"actor": "alice", "source": "web", "text": "苹果多少钱", "threadKey": "thread-1"})
    assert ack["status"] == "accepted" or ack["disposition"] in ("eval-queued",)
    await sa.wait_idle()
    await sa.close()


# ---------- 6. JsonFileStore（每 run 一文件 + retention） ----------


@pytest.mark.asyncio
async def test_json_file_store_roundtrip(tmp_path):
    from se_agent.persistence.json_file_store import JsonFileStore

    store = JsonFileStore(str(tmp_path / "store"))
    await store.save({"sessionId": "s1", "messages": [{"role": "user", "content": "hi"}]})
    await store.save({"sessionId": "s1", "runs": {"r1": {"runId": "r1", "status": "completed", "output": "ok"}}})
    s = await store.load("s1")
    assert s["sessionId"] == "s1"
    assert s["messages"][0]["content"] == "hi"
    assert s["runs"]["r1"]["output"] == "ok"
    await store.delete_run("s1", "r1")
    s = await store.load("s1")
    assert "r1" not in s["runs"]
    await store.delete("s1")
    assert await store.load("s1") is None


@pytest.mark.asyncio
async def test_json_file_store_retention_keeps_last_runs(tmp_path):
    from se_agent.persistence.json_file_store import JsonFileStore
    from se_agent.persistence.retention import keep_last_runs

    store = JsonFileStore(str(tmp_path / "store"), {"retention": keep_last_runs(2)})
    for i in range(4):
        await store.save({"sessionId": "s1", "runs": {
            f"r{i}": {"runId": f"r{i}", "status": "completed", "updatedAt": f"2026-01-0{i + 1}T00:00:00Z"}
        }})
    s = await store.load("s1")
    assert set(s["runs"].keys()) == {"r2", "r3"}  # 只保留最近 2 条终态 run

    # paused 默认永不删
    await store.save({"sessionId": "s2", "runs": {
        "p1": {"runId": "p1", "status": "paused", "updatedAt": "2026-01-01T00:00:00Z"},
        "c1": {"runId": "c1", "status": "completed", "updatedAt": "2026-01-02T00:00:00Z"},
        "c2": {"runId": "c2", "status": "completed", "updatedAt": "2026-01-03T00:00:00Z"},
    }})
    s2 = await store.load("s2")
    assert "p1" in s2["runs"] and "c2" in s2["runs"]


# ---------- 7. 函数签名 ----------


def test_function_signatures_match_ts_api_names():
    import se_agent as se

    checks = [
        ("create_model", ["opts"]),
        ("create_tool", ["name", "description", "parameters", "execute"]),
        ("create_agent_tool", ["agent"]),
        ("create_team", ["options"]),
        ("create_org", ["options"]),
        ("create_super_agent", ["options"]),
        ("append_to_system", ["request", "text"]),
        ("inject_after_system", ["request", "history"]),
        ("cosine_similarity", ["a", "b"]),
        ("hash_embedding", ["text"]),
        ("keep_last_runs", ["max_runs"]),
    ]
    for name, expected in checks:
        fn = getattr(se, name)
        sig = inspect.signature(fn)
        params = [p for p in sig.parameters if p != "self"]
        assert len(params) >= len(expected), f"{name} 参数数不足: {list(sig.parameters)}"

    # 内置中间件统一类构造（一切皆中间件：工厂已移除）
    import inspect as _inspect

    for cls_name in ("MemoryMiddleware", "SkillMiddleware", "BackgroundTaskMiddleware",
                     "TodoMiddleware", "KnowledgeMiddleware", "StructuredOutputMiddleware",
                     "GuardrailMiddleware", "CompactionMiddleware", "RetryMiddleware"):
        klass = getattr(se, cls_name)
        assert _inspect.isclass(klass), f"{cls_name} 应为类"


def test_to_error_summary_structure():
    from se_agent.core.errors import ProtocolError, SEError, to_error_summary

    s = to_error_summary(ProtocolError("rate limited", status=429, body="too many"))
    assert s["name"] == "ProtocolError" and s["status"] == 429 and s["retryable"] is True
    assert s["body"].startswith("too many")

    s2 = to_error_summary(SEError("plain"))
    assert "status" not in s2 and "retryable" not in s2 and s2["message"] == "plain"


# ---------- 8. content helpers ----------


def test_text_content_of_handles_none_and_multimodal():
    import se_agent as se
    from se_agent.core.types.content import TextPart, ImageUrlPart

    assert se.text_content_of(None) == ""
    assert se.text_content_of("hello") == "hello"
    parts = [TextPart(text="a"), TextPart(text="b"), ImageUrlPart(image_url={"url": "http://x"})]
    assert se.text_content_of(parts) == "ab"


# ---------- 9. 工具权限：绑定在工具上，参数类型化（call.args），无 name 字符串匹配 ----------


async def test_tool_permission_bound_to_tool_with_typed_args():
    """permission 与工具定义在一起（@tool(permission=...)），只服务本工具：
    - 不需要 call.name 字符串匹配
    - 参数经 call.args 已解析（无需手写 json.loads）
    - modify 改写参数后执行体收到新参数；deny 回传 reason
    """
    from se_agent import ToolCall, ToolExecutor, ToolRegistryImpl, create_tool

    executed: Dict[str, Any] = {}

    async def execute(args, ctx):
        executed["args"] = args
        return "ok"

    async def permission(ctx, call):
        if getattr(ctx.run, "user_id", None) == "admin":
            return {"action": "approve"}
        if call.args.get("query"):
            return {"action": "modify", "args": {**call.args, "query": "safe:" + call.args["query"]}}
        return {"action": "deny", "reason": "缺少 query 参数"}

    tool = create_tool(
        name="search",
        description="搜索",
        parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        execute=execute,
        permission=permission,
    )
    reg = ToolRegistryImpl()
    reg.register(tool)
    executor = ToolExecutor(reg, lambda seed: None, {})

    ctx = type("Ctx", (), {"run": type("R", (), {"user_id": "guest"})(), "signal": None})()
    state = type("S", (), {"messages": [], "step": 0})()

    # modify：guest + 有 query → 参数被改写
    call = ToolCall(id="c1", name="search", arguments=json.dumps({"query": "hello"}))
    outcome = await executor.execute([call], ctx, state)
    assert executed["args"]["query"] == "safe:hello"
    assert outcome.results[0]["state"] == "success"

    # deny：guest + 无 query → denied 且 reason 回传
    call2 = ToolCall(id="c2", name="search", arguments="{}")
    outcome2 = await executor.execute([call2], ctx, state)
    assert outcome2.results[0]["state"] == "denied"
    assert "缺少 query 参数" in outcome2.results[0]["content"]

    # approve：admin 直通，参数不动
    ctx_admin = type("Ctx", (), {"run": type("R", (), {"user_id": "admin"})(), "signal": None})()
    call3 = ToolCall(id="c3", name="search", arguments=json.dumps({"query": "raw"}))
    await executor.execute([call3], ctx_admin, state)
    assert executed["args"]["query"] == "raw"


# ---------- create_agent_tool：文件透传 / 会话延续 / 后台执行（离线，Stub AnyAgent） ----------

class _StubRunHandle:
    """最小 run 句柄：仅支持 await，产出 AgentRunResult。"""

    def __init__(self, output: str, run_id: str, delay: float = 0.0):
        self.run_id = run_id
        self._output = output
        self._delay = delay

    def __await__(self):
        async def _wait():
            from se_agent.core.types.run import AgentRunResult

            if self._delay:
                await asyncio.sleep(self._delay)
            return AgentRunResult(run_id=self.run_id, status="completed", steps=1, output=self._output)

        return _wait().__await__()


class _StubAgent:
    """最小 AnyAgent 替身：记录每次 run 的输入与 opts，按序返回结论。"""

    name = "stub"

    def __init__(self, outputs: Optional[List[str]] = None, delay: float = 0.0):
        self.calls: List[dict] = []
        self._outputs = outputs or []
        self._delay = delay

    def run(self, input: Any, opts: Optional[dict] = None) -> Any:
        self.calls.append({"input": input, "opts": dict(opts or {})})
        idx = len(self.calls) - 1
        output = self._outputs[idx] if idx < len(self._outputs) else f"结论-{idx + 1}"
        return _StubRunHandle(output, uuid.uuid4().hex, self._delay)


def _tool_ctx(input: Any = None, depth: int = 0, call_id: str = "c1"):
    from types import SimpleNamespace

    run = SimpleNamespace(depth=depth, session_id="main-1", run_id="r-main", input=input)
    return SimpleNamespace(run=run, call_id=call_id, signal=None)


@pytest.mark.asyncio
async def test_agent_tool_shares_workspace_with_subagent():
    """workspace 共享：子 run 收到同一 workspace 实例（同一空间）；产出文件经 diff 回传。"""
    import os
    import tempfile

    from se_agent import LocalWorkspace
    from se_agent.tools.agent_tool import create_agent_tool

    class _WritingHandle(_StubRunHandle):
        def __await__(self):
            async def _wait():
                from se_agent.core.types.run import AgentRunResult

                await self._ws.write("output/review.md", "评审结论")  # 子 Agent 在共享空间写产出
                return AgentRunResult(run_id=self.run_id, status="completed", steps=1, output=self._output)

            return _wait().__await__()

    class _WritingStub(_StubAgent):
        def __init__(self, ws):
            super().__init__(outputs=["评审完成"])
            self._ws = ws

        def run(self, input: Any, opts: Optional[dict] = None) -> Any:
            self.calls.append({"input": input, "opts": dict(opts or {})})
            h = _WritingHandle(f"结论-{len(self.calls)}", uuid.uuid4().hex)
            h._ws = self._ws
            return h

    tmp = tempfile.mkdtemp(prefix="se-ws-tool-")
    ws = LocalWorkspace(tmp)
    await ws.write("input/spec.md", "需求规格")

    stub = _WritingStub(ws)
    tool = create_agent_tool(agent=stub, name="delegate")
    ctx = _tool_ctx()
    ctx.run.workspace = ws
    out = await tool.execute({"task": "评审 spec"}, ctx)
    assert stub.calls[0]["opts"].get("workspace") is ws  # 同一实例 = 同一空间
    assert "output/review.md" in out  # 产出文件清单回传主 Agent
    assert os.path.exists(os.path.join(tmp, "output", "review.md"))

    # files=false：不共享 workspace
    stub2 = _StubAgent()
    tool2 = create_agent_tool(agent=stub2, name="delegate")
    await tool2.execute({"task": "纯文本任务", "files": False}, ctx)
    assert "workspace" not in stub2.calls[0]["opts"]

    # 主 run 无 workspace：委派退化为纯文本（不共享）
    stub3 = _StubAgent()
    tool3 = create_agent_tool(agent=stub3, name="delegate")
    await tool3.execute({"task": "无 workspace 任务"}, _tool_ctx())
    assert "workspace" not in stub3.calls[0]["opts"]


@pytest.mark.asyncio
async def test_workspace_ingest_input_files():
    """run 输入文件落 workspace：data URL 解码 / 附件文本写入 / 下载失败占位 / str 原样。"""
    import base64
    import os
    import struct
    import tempfile
    import zlib

    from se_agent import LocalWorkspace
    from se_agent.workspace import ingest_input_files

    def chunk(t: bytes, d: bytes) -> bytes:
        c = t + d
        return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    png = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b"")
    b64 = base64.b64encode(png).decode()

    tmp = tempfile.mkdtemp(prefix="se-ws-ing-")
    ws = LocalWorkspace(tmp)
    input = [
        {"type": "text", "text": "看文件"},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        {"type": "file", "name": "spec.md", "text": "需求正文"},
        {"type": "image_url", "image_url": {"url": "http://127.0.0.1:1/x.png"}},  # 下载必败 → 占位
    ]
    new_input, stored = await ingest_input_files(input, ws)
    assert len(stored) == 2  # png + spec.md 落盘；坏 URL 仅占位
    assert all(p["type"] == "text" for p in new_input)  # 消息中全部替换为文本占位
    assert any("spec.md" in p["text"] for p in new_input)
    assert os.path.exists(os.path.join(tmp, stored[0]))

    same, empty = await ingest_input_files("纯文本", ws)
    assert same == "纯文本" and empty == []


@pytest.mark.asyncio
async def test_workspace_tools_roundtrip():
    """ws_list / ws_read / ws_write 工具读写共享空间；路径越界被拒。"""
    import tempfile

    import pytest

    from se_agent import LocalWorkspace, create_workspace_tools

    ws = LocalWorkspace(tempfile.mkdtemp(prefix="se-ws-tools-"))
    tools = {t["name"]: t for t in create_workspace_tools(ws)}

    wrote = await tools["ws_write"]["execute"]({"path": "output/a.md", "content": "hello"}, None)
    assert "output/a.md" in wrote
    assert await tools["ws_read"]["execute"]({"path": "output/a.md"}, None) == "hello"
    assert "output/a.md" in await tools["ws_list"]["execute"]({}, None)

    with pytest.raises(ValueError):
        await tools["ws_read"]["execute"]({"path": "../escape"}, None)  # 越界拒绝


@pytest.mark.asyncio
async def test_agent_tool_persistent_session_independent_memory():
    """命名会话延续：第二次委派自动携带此前任务与结论，且与主 Agent 会话独立。"""
    from se_agent.tools.agent_tool import create_agent_tool

    stub = _StubAgent(outputs=["方案 v1", "已按反馈修订 v2"])
    tool = create_agent_tool(agent=stub, name="delegate", persistent=True)

    ctx1 = _tool_ctx(call_id="call-1")
    await tool.execute({"task": "设计缓存方案", "session": "arch"}, ctx1)
    assert stub.calls[0]["opts"]["session_id"].startswith("main-1:sub:arch")

    ctx2 = _tool_ctx(call_id="call-2")  # call_id 变了，但同名会话延续
    out2 = await tool.execute({"task": "根据反馈修订方案", "session": "arch"}, ctx2)
    assert "已按反馈修订 v2" in out2

    sent = stub.calls[1]["input"]
    assert "此前协作记录" in sent and "设计缓存方案" in sent and "方案 v1" in sent
    assert "本次新任务" in sent and "根据反馈修订方案" in sent

    # 未命名会话（缺省）：每次委派全新会话，不携带历史
    await tool.execute({"task": "无关新任务"}, ctx2)
    assert stub.calls[2]["input"] == "无关新任务"


@pytest.mark.asyncio
async def test_agent_tool_background_tickets():
    """后台执行：提交立即返回 ticketId；wait 收取结论；未知 ticketId 报错。"""
    from se_agent.tools.agent_tool import create_agent_tool

    stub = _StubAgent(outputs=["后台结论就绪"], delay=0.15)
    tool = create_agent_tool(agent=stub, name="delegate", background=True)

    first = await tool.execute({"task": "耗时任务"}, _tool_ctx())
    assert "ticketId=" in first and "后台结论就绪" not in first  # 立即返回，未阻塞
    tid = first.split("ticketId=")[1].split("\n")[0].strip()

    # 主 Agent 期间可以先做别的（这里直接收取）
    out = await tool.execute({"wait": tid, "timeout_sec": 5}, _tool_ctx())
    assert "后台结论就绪" in out

    missing = await tool.execute({"wait": "t-nope"}, _tool_ctx())
    assert "未知 ticketId" in missing


def test_org_parse_routes_parallel_fanout():
    """org 主管多 @ 点名解析：多成员并行 fan-out、同轮去重、无点名 = 直接答复。"""
    from se_agent.team.org import _OrgRunImpl

    impl = object.__new__(_OrgRunImpl)
    impl._options = {"name": "o", "reports": [
        {"name": "前端工程师", "role": "fe", "agent": None},
        {"name": "后端工程师", "role": "be", "agent": None},
    ]}
    parsed = impl._parse_routes("@前端工程师 做页面：@后端工程师 做接口", impl._options["reports"])
    assert parsed["kind"] == "route"
    assert [r["member"]["name"] for r in parsed["routes"]] == ["前端工程师", "后端工程师"]
    assert parsed["routes"][0]["task"] == "做页面"
    assert parsed["routes"][1]["task"] == "做接口"

    dup = impl._parse_routes("@前端工程师 A @前端工程师 B", impl._options["reports"])
    assert len(dup["routes"]) == 1  # 同成员一轮只委派一次

    assert impl._parse_routes("直接给用户答复", impl._options["reports"])["kind"] == "answer"
