"""PlanExecuteStrategy（对齐 TS src/runtime/strategies/plan-execute-strategy.ts）。"""
from __future__ import annotations

from typing import Any

from ...core.types.content import text_content_of
from ...core.types.llm import ChatMessage, LLMRequest
from ...core.types.run import StepDecision


class PlanExecuteStrategy:
    """Plan→Execute：先规划再逐步执行（对齐 TS src/runtime/strategies/plan-execute-strategy.ts）。"""

    name = "plan-execute"

    def __init__(self, config: Any) -> None:
        self._config = config

    async def begin(self, ctx: Any, input: Any) -> None:
        instructions = self._config.system_prompt
        if ctx.run.vars:
            for k, v in ctx.run.vars.items():
                instructions = instructions.replace("{{" + k + "}}", str(v))
        # 计划指令前缀
        plan_instructions = (
            instructions + "\n\n"
            "[计划阶段] 先输出一份分步执行计划（每步一行），不要执行工具。"
            "格式：每行以 '- ' 开头。"
        )
        ctx.state.messages = [
            ChatMessage(role="system", content=plan_instructions),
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
        # 如果是计划阶段的纯文本回复，提示模型开始执行
        text = text_content_of(outcome.response.message.content)
        if text.strip().startswith("-"):
            ctx.state.messages.append(
                ChatMessage(
                    role="user",
                    content="计划已明确，开始执行第一步（调用相应工具），完成后汇报并推进到下一步。",
                )
            )
            return StepDecision.cont()
        return StepDecision.finish(text)


def _input_to_content(input: Any) -> Any:
    if isinstance(input, str):
        return input
    if isinstance(input, list):
        return input
    return str(input)
