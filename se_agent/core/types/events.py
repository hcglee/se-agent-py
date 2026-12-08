"""事件体系：SEEvent 基类 + 23 个具体事件（对齐 TS src/core/types/events.ts）。

事件名与子类一一对应：消费侧用 isinstance 判别。
"""
from __future__ import annotations

import time
from typing import (
    Any,
    Dict,
    List,
    Literal,
    Optional,
    Union,
)

from pydantic import BaseModel, ConfigDict

from .llm import ChatMessage, FinishReason, TokenUsage, ToolCall
from .tool import ToolResult


PauseReason = Literal["interrupted", "approval", "external"]


class SEEventBase(BaseModel):
    """事件基座字段：由 Runner 统一填充。"""

    model_config = ConfigDict(extra="allow")
    ts: float
    run_id: str
    parent_run_id: Optional[str] = None
    agent_name: str
    session_id: str


class SEEvent:
    """事件基类：只承载基座字段与 type 名；具体业务字段在子类上。"""

    def __init__(self, base: SEEventBase, type_name: str) -> None:
        self.ts: float = base.ts
        self.run_id: str = base.run_id
        self.parent_run_id: Optional[str] = base.parent_run_id
        self.agent_name: str = base.agent_name
        self.session_id: str = base.session_id
        self.type: str = type_name
        # run 内单调递增序号（Runner 在 emit 边界填充，从 1 开始）：配合 run.from(seq) 断点重放
        self.seq: Optional[int] = None

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} run={self.run_id} ts={self.ts}>"

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, SEEvent):
            return NotImplemented
        return self.type == other.type and self.run_id == other.run_id and self.ts == other.ts

    def __hash__(self) -> int:
        return hash((self.type, self.run_id, self.ts))


# ---------- Seed（Runner 内部发射的纯数据形态） ----------

SeedEvent = Any  # Python 侧用 dict 承载，to_event 工厂分发


# ---------- 具体事件类 ----------


class RunStartedEvent(SEEvent):
    type = "run_started"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_started")
        self.input: str = seed["input"]


class StepStartedEvent(SEEvent):
    type = "step_started"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "step_started")
        self.step: int = seed["step"]


class LLMRequestEvent(SEEvent):
    type = "llm_request"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "llm_request")
        self.step: int = seed["step"]
        self.model: str = seed["model"]
        self.tool_names: List[str] = seed["toolNames"]


class ReasoningDeltaEvent(SEEvent):
    type = "llm_reasoning_delta"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "llm_reasoning_delta")
        self.step: int = seed["step"]
        self.delta: str = seed["delta"]


class TextDeltaEvent(SEEvent):
    type = "llm_text_delta"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "llm_text_delta")
        self.step: int = seed["step"]
        self.delta: str = seed["delta"]


class LLMResponseEvent(SEEvent):
    type = "llm_response"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "llm_response")
        self.step: int = seed["step"]
        self.message: Any = seed["message"]  # ChatMessage
        self.finish_reason: str = seed["finishReason"]
        self.usage: Optional[Any] = seed.get("usage")


class ToolApprovalRequiredEvent(SEEvent):
    """HITL：本批次待决策的工具调用。"""

    type = "tool_approval_required"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "tool_approval_required")
        self.step: int = seed["step"]
        self.calls: List[Any] = seed["calls"]  # List[ToolCall]


class ToolCallStartedEvent(SEEvent):
    type = "tool_call_started"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "tool_call_started")
        self.step: int = seed["step"]
        self.call: Any = seed["call"]  # ToolCall


class ToolCallCompletedEvent(SEEvent):
    type = "tool_call_completed"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "tool_call_completed")
        self.step: int = seed["step"]
        self.result: Any = seed["result"]  # ToolResult
        self.background: Optional[bool] = seed.get("background")


class ToolResultDeltaEvent(SEEvent):
    """工具流式产出块。"""

    type = "tool_result_delta"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "tool_result_delta")
        self.step: int = seed["step"]
        self.call_id: str = seed["callId"]
        self.name: str = seed["name"]
        self.delta: str = seed["delta"]


class RunPausedEvent(SEEvent):
    type = "run_paused"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_paused")
        self.reason: Optional[str] = seed.get("reason")
        self.pending: Optional[List[Any]] = seed.get("pending")  # List[ToolCall]


class RunResumedEvent(SEEvent):
    type = "run_resumed"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_resumed")
        self.resume_data: Dict[str, Any] = seed["resumeData"]


class ExternalInputRequiredEvent(SEEvent):
    """任意点挂起。"""

    type = "external_input_required"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "external_input_required")
        self.step: int = seed["step"]
        self.id: str = seed["id"]
        self.payload: Optional[Any] = seed.get("payload")
        self.persist: bool = seed.get("persist", False)


class MessageInjectedEvent(SEEvent):
    """插话（不中断模式）。"""

    type = "message_injected"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "message_injected")
        self.step: int = seed["step"]
        self.message: Any = seed["message"]  # ChatMessage
        self.mode: str = seed.get("mode", "inject")


class StepCompletedEvent(SEEvent):
    type = "step_completed"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "step_completed")
        self.step: int = seed["step"]


class HeartbeatEvent(SEEvent):
    """心跳：通道静默期保活。"""

    type = "heartbeat"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "heartbeat")
        self.step: int = seed["step"]


class RunCompletedEvent(SEEvent):
    type = "run_completed"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_completed")
        self.output: str = seed["output"]
        self.steps: int = seed["steps"]
        self.usage: Optional[Any] = seed.get("usage")


class RunFailedEvent(SEEvent):
    type = "run_failed"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_failed")
        self.error: Dict[str, Any] = seed["error"]  # ErrorSummary: {name, message, status?, retryable?, body?}


class RunCancelledEvent(SEEvent):
    type = "run_cancelled"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "run_cancelled")
        self.reason: Optional[str] = seed.get("reason")


class SECustomEvent(SEEvent):
    """唯一逃生舱：工具/策略自定义事件。"""

    type = "custom"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "custom")
        self.name: str = seed["name"]
        self.payload: Any = seed["payload"]


class MemoryCompactedEvent(SEEvent):
    """记忆压缩完成：应用据此提示"较早对话已压缩"，消除"界面看得见、模型看不见"的落差。"""

    type = "memory_compacted"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "memory_compacted")
        self.before: int = seed["before"]  # 压缩前消息条数
        self.after: int = seed["after"]  # 压缩后消息条数（含摘要消息，若有）
        self.removed: int = seed["removed"]  # 被移除的条数
        self.summarized: bool = seed.get("summarized", False)  # 是否生成了摘要


class MemoryWarningEvent(SEEvent):
    """记忆落账失败（非致命）：run 仍成功，但本轮对话未进入历史。"""

    type = "memory_warning"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "memory_warning")
        self.phase: str = seed.get("phase", "append")  # 失败阶段（当前仅 append）
        self.error: str = seed["error"]  # 错误描述（str(err)）


class PersistenceWarningEvent(SEEvent):
    """持久化失败（非致命）：run 仍成功，但会话/运行记录未保存。"""

    type = "persistence_warning"

    def __init__(self, base: SEEventBase, seed: Dict[str, Any]) -> None:
        super().__init__(base, "persistence_warning")
        self.phase: str = seed.get("phase", "persist")  # 失败阶段（当前仅 persist）
        self.error: str = seed["error"]


# ---------- Seed → 类实例 ----------


def to_event(base: SEEventBase, seed: Dict[str, Any]) -> SEEvent:
    """穷尽分发：漏分支时直接 KeyError，保证 Seed 与子类同步。"""
    t = seed["type"]
    if t == "run_started":
        return RunStartedEvent(base, seed)
    if t == "step_started":
        return StepStartedEvent(base, seed)
    if t == "llm_request":
        return LLMRequestEvent(base, seed)
    if t == "llm_reasoning_delta":
        return ReasoningDeltaEvent(base, seed)
    if t == "llm_text_delta":
        return TextDeltaEvent(base, seed)
    if t == "llm_response":
        return LLMResponseEvent(base, seed)
    if t == "tool_approval_required":
        return ToolApprovalRequiredEvent(base, seed)
    if t == "tool_call_started":
        return ToolCallStartedEvent(base, seed)
    if t == "tool_result_delta":
        return ToolResultDeltaEvent(base, seed)
    if t == "tool_call_completed":
        return ToolCallCompletedEvent(base, seed)
    if t == "run_paused":
        return RunPausedEvent(base, seed)
    if t == "run_resumed":
        return RunResumedEvent(base, seed)
    if t == "external_input_required":
        return ExternalInputRequiredEvent(base, seed)
    if t == "message_injected":
        return MessageInjectedEvent(base, seed)
    if t == "step_completed":
        return StepCompletedEvent(base, seed)
    if t == "heartbeat":
        return HeartbeatEvent(base, seed)
    if t == "run_completed":
        return RunCompletedEvent(base, seed)
    if t == "run_failed":
        return RunFailedEvent(base, seed)
    if t == "run_cancelled":
        return RunCancelledEvent(base, seed)
    if t == "memory_compacted":
        return MemoryCompactedEvent(base, seed)
    if t == "memory_warning":
        return MemoryWarningEvent(base, seed)
    if t == "persistence_warning":
        return PersistenceWarningEvent(base, seed)
    if t == "custom":
        return SECustomEvent(base, seed)
    raise KeyError(f"未知事件类型: {t}")


def make_base(
    run_id: str,
    agent_name: str,
    session_id: str,
    parent_run_id: Optional[str] = None,
    ts: Optional[float] = None,
) -> SEEventBase:
    return SEEventBase(
        ts=ts if ts is not None else time.time(),
        run_id=run_id,
        parent_run_id=parent_run_id,
        agent_name=agent_name,
        session_id=session_id,
    )
