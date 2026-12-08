"""LLM 契约层（对齐 TS src/core/types/llm.ts）。"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict

from .content import ContentPart


Role = Literal["system", "user", "assistant", "tool"]
FinishReason = Literal["stop", "tool_calls", "length", "content_filter", "error"]


class ToolCall(BaseModel):
    """线上格式的工具调用；回填 tool 消息时 toolCallId 严格配对。"""

    model_config = ConfigDict(extra="allow")
    id: str
    name: str
    arguments: str  # 保持线上格式的原始 JSON 串

    @property
    def args(self) -> Dict[str, Any]:
        """已解析的参数 dict（权限/工具逻辑直接取参，无需手写 json.loads；非法 JSON 返回 {}）。"""
        try:
            parsed = json.loads(self.arguments)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def with_args(self, new_args: Dict[str, Any]) -> "ToolCall":
        """返回替换参数后的新 ToolCall（modify 决策用）。"""
        return self.model_copy(update={"arguments": json.dumps(new_args, ensure_ascii=False)})


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="allow")
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChatMessage(BaseModel):
    """Chat Completions 语义的消息。"""

    model_config = ConfigDict(extra="allow")
    role: Role
    # 多模态核心：字符串或 parts 数组；协议层原样序列化。null 仅在 assistant 携带 toolCalls 的响应中
    content: Union[str, List[ContentPart], None] = None
    tool_calls: Optional[List[ToolCall]] = None  # 仅 assistant 消息
    tool_call_id: Optional[str] = None  # 仅 tool 消息
    name: Optional[str] = None


class JsonSchemaObject(BaseModel):
    """JSON Schema；Python 侧用 Dict[str, Any] 表示更灵活（对齐 TS type 字面联合）。"""

    model_config = ConfigDict(extra="allow")
    type: str = "object"


# 为与 TS 契约一致，也接受纯 dict：JsonSchemaDict = dict[str, Any]
JsonSchemaDict = Dict[str, Any]


class ToolSchema(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str
    description: str
    parameters: Dict[str, Any]


ToolChoice = Union[
    Literal["none", "auto", "required"],
    Dict[str, Any],  # {"type": "function", "function": {"name": "..."}}
]


class LLMRequest(BaseModel):
    model_config = ConfigDict(extra="allow")
    model: Optional[str] = None
    messages: List[ChatMessage]
    tools: Optional[List[ToolSchema]] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    tool_choice: Optional[ToolChoice] = None
    provider_options: Optional[Dict[str, Any]] = None


class LLMResponse(BaseModel):
    model_config = ConfigDict(extra="allow")
    message: ChatMessage
    finish_reason: FinishReason
    usage: Optional[TokenUsage] = None
    raw: Optional[Any] = None


class _LLMStreamEventBase(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="allow")


# LLM 流式事件（协议层产出）——用 TypedDict 风格的 pydantic 模型
class TextDeltaStream(_LLMStreamEventBase):
    type: Literal["text_delta"] = "text_delta"
    delta: str


class ReasoningDeltaStream(_LLMStreamEventBase):
    type: Literal["reasoning_delta"] = "reasoning_delta"
    delta: str


class ToolCallDeltaStream(_LLMStreamEventBase):
    type: Literal["tool_call_delta"] = "tool_call_delta"
    index: int
    id: Optional[str] = None
    name: Optional[str] = None
    args_delta: str = ""


class ContentPartStream(_LLMStreamEventBase):
    type: Literal["content_part"] = "content_part"
    part: ContentPart


class FinishStream(_LLMStreamEventBase):
    type: Literal["finish"] = "finish"
    reason: FinishReason
    usage: Optional[TokenUsage] = None


class ErrorStream(_LLMStreamEventBase):
    type: Literal["error"] = "error"
    error: Any


LLMStreamEvent = Union[
    TextDeltaStream,
    ReasoningDeltaStream,
    ToolCallDeltaStream,
    ContentPartStream,
    FinishStream,
    ErrorStream,
]


class Model(ABC):
    """用户面的模型抽象：createModel(...) 产出。"""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    def supports_stream(self) -> Optional[bool]:
        """不支持流式时 Runner 自动降级 complete。"""
        return True

    @abstractmethod
    async def complete(
        self,
        req: LLMRequest,
        opts: Optional[Dict[str, Any]] = None,
    ) -> LLMResponse: ...

    @abstractmethod
    def stream(
        self,
        req: LLMRequest,
        opts: Optional[Dict[str, Any]] = None,
    ) -> AsyncIterator[LLMStreamEvent]: ...
