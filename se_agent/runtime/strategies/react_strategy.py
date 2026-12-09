"""ReActStrategy（对齐 TS src/runtime/strategies/react-strategy.ts）。"""
from __future__ import annotations

from typing import Any

from ...core.types.content import text_content_of
from ...core.types.llm import ChatMessage, LLMRequest
from ...core.types.run import StepDecision


class ReActStrategy:
    """默认编排策略：ReAct（Reason → Action(tool_calls) → Observation → 循环）。"""

    name = "react"

    def __init__(self, config: Any) -> None:
        self._config = config

    def _render_instructions(self, vars: dict | None) -> str:
        text = self._config.system_prompt
        if vars:
            for k, v in vars.items():
                text = text.replace("{{" + k + "}}", str(v))
        return text

    async def begin(self, ctx: Any, input: Any) -> None:
        instructions = self._render_instructions(ctx.run.vars)
        ctx.state.messages = [
            ChatMessage(role="system", content=instructions),
            ChatMessage(role="user", content=_input_to_content(input)),
        ]

    async def build_request(self, ctx: Any) -> LLMRequest:
        return LLMRequest(
            messages=ctx.state.messages,
            tools=ctx.tools.schemas(),
            temperature=getattr(self._config, "temperature", None),
        )

    async def after_step(self, ctx: Any, outcome: Any) -> StepDecision:
        tcs = outcome.response.message.tool_calls
        if tcs:
            return StepDecision.cont()
        content_text = text_content_of(outcome.response.message.content)
        return StepDecision.finish(content_text)


def _input_to_content(input: Any) -> Any:
    if isinstance(input, str):
        return input
    if isinstance(input, list):
        return input
    return str(input)
