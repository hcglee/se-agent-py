"""GuardrailMiddleware（对齐 TS src/middleware/guardrail-middleware.ts）：输入/输出护栏，
证明"护栏 = 洋葱中间件"的端口表达力。刻意不引入一等 guardrail 抽象（哲学：能力经
中间件引入，内核只认三个钩子）。

- input：每次 run 的第一次 LLM 调用前检查本次 run 输入（once_per_run 只查一次），
  拦截 → 短路产出固定拒绝响应（不发真实请求；run 正常 completed，output 为拒绝文案）
- output：每次 LLM 响应后检查响应文本，命中 → 响应替换为拒绝文案
- 工具级管控不用这里：用工具声明内的 permission（与工具内聚）。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from ..core.types.content import text_content_of
from ..core.types.llm import ChatMessage, LLMResponse
from .inject import once_per_run

DEFAULT_REFUSAL = lambda reason=None: (  # noqa: E731
    f"抱歉，该请求已被安全护栏拦截{f'：{reason}' if reason else '（触发安全策略）'}。"
)


class GuardrailMiddleware:
    name = "guardrail"

    def __init__(self, options: Optional[Dict[str, Any]] = None) -> None:
        options = options or {}
        self._input: Optional[Callable[..., Any]] = options.get("input")
        self._output: Optional[Callable[..., Any]] = options.get("output")
        self._refusal: Callable[..., str] = options.get("refusal") or DEFAULT_REFUSAL
        self._input_checked_runs = {"run_id": None}

    def _refusal_response(self, reason: Optional[str] = None, usage: Any = None) -> LLMResponse:
        resp = LLMResponse(
            message=ChatMessage(role="assistant", content=self._refusal(reason)),
            finish_reason="stop",
        )
        if usage is not None:
            resp.usage = usage
        return resp

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        if self._input and once_per_run(scope.run.run_id, self._input_checked_runs):
            decision = await _maybe_await(self._input(scope.run.input or ""))
            if decision:
                reason = decision.get("reason") if isinstance(decision, dict) else None
                scope.response = self._refusal_response(reason)  # 短路：洋葱不内传，不发真实请求
                return
        await next()
        if self._output and scope.response is not None:
            text = text_content_of(scope.response.message.content)
            decision = await _maybe_await(self._output(text))
            if decision:
                reason = decision.get("reason") if isinstance(decision, dict) else None
                usage = getattr(scope.response, "usage", None)
                scope.response = self._refusal_response(reason, usage)


async def _maybe_await(v: Any) -> Any:
    import inspect

    if inspect.isawaitable(v):
        return await v
    return v
