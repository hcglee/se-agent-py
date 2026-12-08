"""Middleware 契约（对齐 TS src/core/types/middleware.ts）。"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Protocol, runtime_checkable

from .llm import LLMRequest, LLMResponse, ToolCall, ChatMessage
from .run import RunContext, AgentRunResult, RunInput
from .tool import Tool, ToolResult


# ---------- 阶段零：整次 run ----------


class RunScope(Protocol):
    run: RunContext
    input: Any  # RunInput
    result: Optional[AgentRunResult]
    messages: Optional[List[ChatMessage]]  # next() 之后由内核填充：本次 run 新增的消息增量
    warnings: List[Any]  # 非致命告警收集（内核创建；随 AgentRunResult.warnings 透出）
    error: Optional[Any]


RunMiddleware = Callable[[RunScope, Callable[..., Any]], Any]


# ---------- 阶段一：LLM 调用 ----------


class LLMCallScope(Protocol):
    run: RunContext
    request: LLMRequest
    response: Optional[LLMResponse]
    error: Optional[Any]


LLMMiddleware = Callable[[LLMCallScope, Callable[..., Any]], Any]


# ---------- 阶段二：工具执行 ----------


class ActingScope(Protocol):
    run: RunContext
    step: int
    calls: List[ToolCall]
    results: Optional[List[ToolResult]]
    error: Optional[Any]


ActingMiddleware = Callable[[ActingScope, Callable[..., Any]], Any]


# ---------- 组合 ----------


class AgentMiddleware(Protocol):
    """一个中间件可选实现任意阶段子集。"""

    name: Optional[str] = None
    tools: Optional[List[Tool]] = None
    on_run: Optional[RunMiddleware] = None
    on_llm_call: Optional[LLMMiddleware] = None
    on_acting: Optional[ActingMiddleware] = None
