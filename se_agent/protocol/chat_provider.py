"""Chat Completions 协议实现（对齐 TS src/protocol/chat-provider.ts）。"""
from __future__ import annotations

import json
import os
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from ..core.errors import CancelledError, ProtocolError, is_abort_like
from ..core.types.llm import (
    ChatMessage,
    FinishReason,
    LLMRequest,
    LLMResponse,
    LLMStreamEvent,
    Model,
    TextDeltaStream,
    ReasoningDeltaStream,
    ToolCallDeltaStream,
    FinishStream,
    ErrorStream,
    ToolSchema,
)


class ModelOptions:
    def __init__(
        self,
        *,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        request_usage: bool = True,
        timeout_ms: int = 120000,
        name: Optional[str] = None,
        provider_options: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("SE_BASE_URL") or "").rstrip("/")
        self.api_key = api_key or os.environ.get("SE_API_KEY")
        self.model = model or os.environ.get("SE_MODEL")
        self.headers = headers or {}
        self.request_usage = request_usage
        self.timeout_ms = timeout_ms
        self.name = name or self.model or "model"
        self.provider_options = provider_options
        if not self.base_url:
            raise ProtocolError("缺少 baseURL：请通过 options.base_url 或环境变量 SE_BASE_URL 指定服务地址")


def _build_body(req: LLMRequest, stream: bool, request_usage: bool, model_default: Optional[str], provider_default: Optional[Dict[str, Any]]) -> dict:
    body: dict = {"messages": [_msg_to_dict(m) for m in req.messages]}
    effective_model = req.model or model_default
    if effective_model:
        body["model"] = effective_model
    if stream:
        body["stream"] = True
        if request_usage:
            body["stream_options"] = {"include_usage": True}
    if req.tools:
        body["tools"] = [_schema_to_dict(s) for s in req.tools]
    if req.tool_choice is not None:
        body["tool_choice"] = req.tool_choice
    if req.temperature is not None:
        body["temperature"] = req.temperature
    if req.max_tokens is not None:
        body["max_tokens"] = req.max_tokens
    providers = dict(provider_default or {})
    providers.update(req.provider_options or {})
    if providers:
        body.update(providers)
    return body


def _msg_to_dict(m: ChatMessage) -> dict:
    d: dict = {"role": m.role}
    if m.content is None:
        if m.tool_calls:
            d["content"] = None
            d["tool_calls"] = [
                {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": tc.arguments}}
                for tc in m.tool_calls
            ]
        else:
            d["content"] = ""
    elif isinstance(m.content, list):
        d["content"] = [
            p.model_dump(exclude_none=True) if hasattr(p, "model_dump") else dict(p)
            for p in m.content
        ]
    else:
        d["content"] = m.content
    if m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    if m.name:
        d["name"] = m.name
    return d


def _schema_to_dict(s: Any) -> dict:
    """tools 元素可能是 ToolSchema dict、线上格式 dict 或 Tool 对象——统一输出线上格式。"""
    if isinstance(s, dict):
        fn = s.get("function")
        if fn is not None and isinstance(fn, dict):
            return s  # 已是线上格式 {type: "function", function: {...}}
        return {
            "type": "function",
            "function": {
                "name": s.get("name"),
                "description": s.get("description"),
                "parameters": s.get("parameters"),
            },
        }
    return {
        "type": "function",
        "function": {
            "name": getattr(s, "name", None),
            "description": getattr(s, "description", None),
            "parameters": getattr(s, "parameters", None),
        },
    }


SILICONFLOW_BASE_URL = "https://api.siliconflow.cn/v1"


def create_siliconflow_model(*, model: Optional[str] = None, **kwargs: Any) -> ChatCompletionsProvider:
    """Create an OpenAI-compatible SiliconFlow model from environment settings.

    Read ``SILICONFLOW_API_KEY`` and ``SILICONFLOW_MODEL`` at call time.
    ``SE_API_KEY`` / ``SE_MODEL`` / ``SE_BASE_URL`` remain generic fallbacks. No model ID or
    credential is embedded in the package.
    """
    api_key = kwargs.pop("api_key", None) or os.environ.get("SILICONFLOW_API_KEY") or os.environ.get("SE_API_KEY")
    if not api_key:
        raise ProtocolError("缺少 SILICONFLOW_API_KEY（或 SE_API_KEY）环境变量")
    effective_model = model or os.environ.get("SILICONFLOW_MODEL") or os.environ.get("SE_MODEL")
    if not effective_model:
        raise ProtocolError("缺少 SILICONFLOW_MODEL 环境变量")
    opts = ModelOptions(
        base_url=kwargs.pop("base_url", None)
        or os.environ.get("SILICONFLOW_BASE_URL")
        or os.environ.get("SE_BASE_URL")
        or SILICONFLOW_BASE_URL,
        api_key=api_key,
        model=effective_model,
        **kwargs,
    )
    return ChatCompletionsProvider(opts)


class ChatCompletionsProvider:
    """手写 fetch + SSE，零 LLM SDK 依赖（Python 侧用 httpx）。"""

    def __init__(self, opts: ModelOptions) -> None:
        self._opts = opts
        self.name = opts.name
        self.supports_stream = True

    def _headers(self) -> Dict[str, str]:
        h: Dict[str, str] = {"content-type": "application/json", **self._opts.headers}
        if self._opts.api_key:
            h["authorization"] = f"Bearer {self._opts.api_key}"
        return h

    def _endpoint(self) -> str:
        return f"{self._opts.base_url}/chat/completions"

    async def _do_request(self, body: dict, call_opts: Optional[dict]) -> httpx.Response:
        timeout = httpx.Timeout(self._opts.timeout_ms / 1000)
        client = httpx.AsyncClient(timeout=timeout)
        try:
            resp = await client.post(
                self._endpoint(),
                content=json.dumps(body, ensure_ascii=False, default=str),
                headers=self._headers(),
            )
        except (httpx.TimeoutException, httpx.ReadTimeout) as e:
            await client.aclose()
            raise ProtocolError(
                f"请求超时（timeoutMs={self._opts.timeout_ms}）",
            ) from e
        except httpx.RequestError as e:
            await client.aclose()
            raise ProtocolError(f"网络请求失败: {e}") from e
        except Exception as e:
            await client.aclose()
            if is_abort_like(e):
                raise CancelledError()
            raise
        if not resp.is_success:
            text = (resp.text or "")[:500]
            await client.aclose()
            raise ProtocolError(
                f"服务返回 {resp.status_code}: {text}",
                status=resp.status_code,
                body=text,
            )
        # 把 client 保存在 resp 上以便调用方关闭
        resp._client = client  # type: ignore[attr-defined]
        return resp

    # ---------- Model ----------

    async def complete(self, req: LLMRequest, opts: Optional[dict] = None) -> LLMResponse:
        body = _build_body(req, False, False, self._opts.model, self._opts.provider_options)
        resp = await self._do_request(body, opts)
        try:
            data = resp.json()
        finally:
            await getattr(resp, "_client").aclose()
        return _from_raw(data)

    async def stream(self, req: LLMRequest, opts: Optional[dict] = None) -> AsyncIterator[LLMStreamEvent]:
        body = _build_body(req, True, self._opts.request_usage, self._opts.model, self._opts.provider_options)
        resp = await self._do_request(body, opts)
        try:
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                if line.startswith("data:"):
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    async for ev in _parse_stream_chunk(chunk):
                        yield ev
        finally:
            await getattr(resp, "_client").aclose()


async def _parse_stream_chunk(chunk: dict):
    choices = chunk.get("choices") or []
    usage = chunk.get("usage")
    if not choices:
        if usage:
            yield FinishStream(reason="stop", usage=_usage_from_raw(usage))
        return
    c = choices[0]
    delta = c.get("delta") or {}
    finish = c.get("finish_reason")
    # text_delta
    text = delta.get("content")
    if text:
        yield TextDeltaStream(delta=text)
    # reasoning
    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
    if reasoning:
        yield ReasoningDeltaStream(delta=reasoning)
    # tool_call_delta
    tool_calls = delta.get("tool_calls") or []
    for tc in tool_calls:
        idx = tc.get("index", 0)
        id_ = tc.get("id")
        name = tc.get("function", {}).get("name")
        args = tc.get("function", {}).get("arguments", "")
        yield ToolCallDeltaStream(index=idx, id=id_, name=name, args_delta=args)
    if finish:
        yield FinishStream(reason=_map_finish_reason(finish), usage=_usage_from_raw(usage))


def _map_finish_reason(fr: str) -> str:
    mapping = {
        "stop": "stop",
        "tool_calls": "tool_calls",
        "length": "length",
        "content_filter": "content_filter",
        "function_call": "tool_calls",
    }
    return mapping.get(fr, "stop")


def _usage_from_raw(u: Optional[dict]):
    if not u:
        return None
    return {
        "prompt_tokens": u.get("prompt_tokens", 0),
        "completion_tokens": u.get("completion_tokens", 0),
        "total_tokens": u.get("total_tokens", 0),
    }


def _from_raw(data: dict) -> LLMResponse:
    choices = data.get("choices") or []
    if not choices:
        return LLMResponse(message=ChatMessage(role="assistant", content=None), finish_reason="stop")
    c = choices[0]
    msg_raw = c.get("message") or {}
    msg = ChatMessage(
        role="assistant",
        content=msg_raw.get("content"),
        tool_calls=[
            {
                "id": tc.get("id", ""),
                "name": tc.get("function", {}).get("name", ""),
                "arguments": tc.get("function", {}).get("arguments", "{}"),
            }
            for tc in msg_raw.get("tool_calls", [])
        ] or None,
    )
    usage = _usage_from_raw(data.get("usage"))
    return LLMResponse(
        message=msg,
        finish_reason=_map_finish_reason(c.get("finish_reason", "stop")),
        usage=usage,
    )


# ---------- 用户入口 ----------


def create_model(opts: Optional[ModelOptions] = None) -> Model:
    return ChatCompletionsProvider(opts or ModelOptions())
