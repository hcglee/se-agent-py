"""工具契约（对齐 TS src/core/types/tool.ts）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import (
    Any,
    AsyncIterator,
    Callable,
    Dict,
    Literal,
    Optional,
    Protocol,
    TypedDict,
    Union,
    runtime_checkable,
)

from pydantic import BaseModel, ConfigDict


class ToolResultState(str):
    """工具结果状态（对齐 TS ToolResultState）。"""

    SUCCESS = "success"
    ERROR = "error"
    DENIED = "denied"
    CANCELLED = "cancelled"


class ToolResult(BaseModel):
    """单个工具调用的结果（ToolExecutor 产出，runner 回填 tool 消息）。"""

    model_config = ConfigDict(extra="allow")
    call_id: str
    name: str
    content: str
    state: str = "success"  # success | error | denied | cancelled
    data: Optional[Any] = None


# ---------- 权限决策 ----------

class ApproveDecision(TypedDict):
    action: Literal["approve"]


class DenyDecision(TypedDict, total=False):
    action: Literal["deny"]
    reason: Optional[str]


class ModifyDecision(TypedDict):
    action: Literal["modify"]
    args: Dict[str, Any]


ToolPermissionDecision = Union[ApproveDecision, DenyDecision, ModifyDecision]


# ---------- 工具流式产出 ----------

ToolStreamChunk = Union[str, Dict[str, Any]]  # 含 delta / data 键时识别


# ---------- ToolContext ----------

class ToolContext(Protocol):
    run: Any  # RunContext
    call_id: str
    signal: Any  # asyncio.Event 风格取消信号
    suspend: Callable[..., Any]


# ---------- Tool ----------

ToolPermission = Union[str, Callable[..., Any]]  # "deny" | func

ToolOutput = Union[str, Dict[str, Any]]  # str | {content, data}


class Tool(Protocol):
    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema
    parallel: Optional[bool] = None
    permission: Optional[Any] = None  # "deny" | ToolPermission func
    background: Optional[bool] = None
    terminates: Optional[bool] = None

    async def execute(
        self, args: Dict[str, Any], ctx: ToolContext
    ) -> Union[ToolOutput, AsyncIterator[Any]]: ...


@runtime_checkable
class ToolRegistry(Protocol):
    def register(self, tool: Tool) -> None: ...
    def unregister(self, name: str) -> None: ...
    def get(self, name: str) -> Optional[Tool]: ...
    def has(self, name: str) -> bool: ...
    def list(self) -> list: ...
    def schemas(self) -> list: ...


class BackgroundTaskStore(Protocol):
    async def status(self, task_id: str) -> dict: ...
    async def wait(
        self, task_id: str, timeout_ms: int, signal: Any
    ) -> dict: ...
