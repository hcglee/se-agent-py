"""示例公共渲染助手：把事件流渲染成易读的控制台输出（自包含，仅依赖 se_agent）。

用法（任一示例）：

    from _render import render_run

    run = agent.run("...")
    output = await render_run(run)          # 流式渲染：思考框 / 正文 / 工具行
    result = await run                      # 之后再取终值

效果：
- 思考模型先吐 reasoning：灰色框线包裹（┌────── 思考过程 ──────┐ … └────── 思考结束 ──────┘）
- 正文 TextDelta 原样流式输出（返回值即正文全文）
- 工具调用打印 ▶ 开始行 + ✓/✗/⛔ 结果行（show_tools=False 关闭）
- 多角色（Team/Org/SuperAgent）检测到 agent_name 变化时自动打印 ── [角色] ── 分隔
"""
from __future__ import annotations

import sys
from typing import Any

from se_agent import (
    ReasoningDeltaEvent,
    TextDeltaEvent,
    ToolCallCompletedEvent,
    ToolCallStartedEvent,
)

DIM = "\x1b[2m"
RESET = "\x1b[0m"
CYAN = "\x1b[36m"
GREEN = "\x1b[32m"
YELLOW = "\x1b[33m"
RED = "\x1b[31m"

REASONING_HEAD = f"{DIM}┌────── 思考过程 ──────┐{RESET}"
REASONING_TAIL = f"{DIM}└────── 思考结束 ──────┘{RESET}"

_STATE_MARK = {
    "success": f"{GREEN}✓{RESET}",
    "error": f"{RED}✗{RESET}",
    "denied": f"{YELLOW}⛔{RESET}",
}


def _summarize(text: Any, limit: int = 110) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class StreamRenderer:
    """事件 → 控制台渲染器：isinstance 判别事件子类，收窄即得完整字段。"""

    def __init__(self, show_tools: bool = True, show_role: bool = False) -> None:
        self.in_reasoning = False
        self.show_tools = show_tools
        self.show_role = show_role
        self.output = ""
        self._last_agent: str | None = None

    def feed(self, ev: Any) -> None:
        agent_name = getattr(ev, "agent_name", None)
        if self.show_role and agent_name and agent_name != self._last_agent:
            self._last_agent = agent_name
            # 角色切换时先收掉思考框，再打分隔行
            self._close_reasoning()
            sys.stdout.write(f"\n{DIM}── [{agent_name}] ──{RESET}\n")
        if isinstance(ev, ReasoningDeltaEvent):
            if not self.in_reasoning:
                self.in_reasoning = True
                sys.stdout.write("\n" + REASONING_HEAD + "\n")
            sys.stdout.write(f"{DIM}{ev.delta}{RESET}")
        elif isinstance(ev, TextDeltaEvent):
            self._close_reasoning()
            self.output += ev.delta
            sys.stdout.write(ev.delta)
        elif self.show_tools and isinstance(ev, ToolCallStartedEvent):
            sys.stdout.write(f"\n{CYAN}▶ 工具 {ev.call.name} {ev.call.args}{RESET}")
        elif self.show_tools and isinstance(ev, ToolCallCompletedEvent):
            result = ev.result
            state = result.get("state", "") if isinstance(result, dict) else getattr(result, "state", "")
            name = result.get("name", "") if isinstance(result, dict) else getattr(result, "name", "")
            content = result.get("content", "") if isinstance(result, dict) else getattr(result, "content", "")
            mark = _STATE_MARK.get(state, "·")
            sys.stdout.write(f"\n{mark} {name} [{state}] {_summarize(content)}\n")
        sys.stdout.flush()

    def _close_reasoning(self) -> None:
        if self.in_reasoning:
            self.in_reasoning = False
            sys.stdout.write("\n" + REASONING_TAIL + "\n")

    def close(self) -> None:
        self._close_reasoning()
        sys.stdout.flush()


async def render_run(run: Any, *, show_tools: bool = True, show_role: bool = False) -> str:
    """消费 run 的事件流并渲染；返回正文全文。run 消费完仍可 await 拿终值。"""
    renderer = StreamRenderer(show_tools=show_tools, show_role=show_role)
    async for ev in run:
        renderer.feed(ev)
    renderer.close()
    return renderer.output
