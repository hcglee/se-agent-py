"""示例公共渲染助手：把事件流渲染成易读的控制台输出（自包含，仅依赖 se_agent）。

用法（任一示例）：

    from _render import render_run

    run = agent.run("...")
    output = await render_run(run)          # 流式渲染：思考框 / 正文 / 工具行
    result = await run                      # 之后再取终值

效果：
- 思考模型先吐 reasoning：灰色框线包裹（┌────── 思考过程 ──────┐ … └────── 思考结束 ──────┘）
- 打字机节奏输出：正文 20ms/字符、思考 6ms/字符（可调）；
  单个 delta 过大时自动压缩总延时（避免非流式大段文本拖慢输出）
- 正文 TextDelta 逐字符流式输出（返回值即正文全文）
- 工具调用打印 ▶ 开始行（参数截断）+ ✓/✗/⛔ 结果行（show_tools=False 关闭）
- 多角色（Team/Org/SuperAgent）检测到 agent_name 变化时自动打印 ── [角色] ── 分隔
"""
from __future__ import annotations

import sys
import time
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

# 打字机默认节奏（秒/字符）与单 delta 延时上限（秒）
TEXT_DELAY = 0.02
REASONING_DELAY = 0.006
MAX_DELAY_PER_DELTA = 0.25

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

    def __init__(
        self,
        show_tools: bool = True,
        show_role: bool = False,
        typewriter: bool = True,
        text_delay: float = TEXT_DELAY,
        reasoning_delay: float = REASONING_DELAY,
    ) -> None:
        self.in_reasoning = False
        self.show_tools = show_tools
        self.show_role = show_role
        self.typewriter = typewriter
        self.text_delay = text_delay
        self.reasoning_delay = reasoning_delay
        self.output = ""
        self._last_agent: str | None = None

    def _write(self, text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def _typewriter(self, text: str, delay: float) -> None:
        """逐字符输出制造打字机节奏；单 delta 过大时压缩总延时。"""
        if not self.typewriter or delay <= 0 or len(text) <= 1:
            self._write(text)
            return
        per_char = min(delay, MAX_DELAY_PER_DELTA / len(text))
        for ch in text:
            sys.stdout.write(ch)
            sys.stdout.flush()
            time.sleep(per_char)

    def feed(self, ev: Any) -> None:
        is_reasoning = isinstance(ev, ReasoningDeltaEvent)
        if not is_reasoning:
            # 任何非思考事件（正文/工具/角色切换）到达即收掉思考框，保证框线完整
            self._close_reasoning()
        agent_name = getattr(ev, "agent_name", None)
        if self.show_role and agent_name and agent_name != self._last_agent:
            self._last_agent = agent_name
            self._write(f"\n{DIM}── [{agent_name}] ──{RESET}\n")
        if is_reasoning:
            if not self.in_reasoning:
                self.in_reasoning = True
                self._write("\n" + REASONING_HEAD + "\n" + DIM)
            self._typewriter(ev.delta, self.reasoning_delay)
        elif isinstance(ev, TextDeltaEvent):
            self.output += ev.delta
            self._typewriter(ev.delta, self.text_delay)
        elif self.show_tools and isinstance(ev, ToolCallStartedEvent):
            args = _summarize(ev.call.args, 80)
            self._write(f"\n{CYAN}▶ 工具 {ev.call.name} {args}{RESET}")
        elif self.show_tools and isinstance(ev, ToolCallCompletedEvent):
            result = ev.result
            state = result.get("state", "") if isinstance(result, dict) else getattr(result, "state", "")
            name = result.get("name", "") if isinstance(result, dict) else getattr(result, "name", "")
            content = result.get("content", "") if isinstance(result, dict) else getattr(result, "content", "")
            mark = _STATE_MARK.get(state, "·")
            self._write(f"\n{mark} {name} [{state}] {_summarize(content)}\n")
        else:
            sys.stdout.flush()

    def _close_reasoning(self) -> None:
        if self.in_reasoning:
            self.in_reasoning = False
            self._write(RESET + "\n" + REASONING_TAIL + "\n")

    def close(self) -> None:
        self._close_reasoning()
        sys.stdout.flush()


async def render_run(
    run: Any,
    *,
    show_tools: bool = True,
    show_role: bool = False,
    typewriter: bool = True,
    text_delay: float = TEXT_DELAY,
    reasoning_delay: float = REASONING_DELAY,
) -> str:
    """消费 run 的事件流并渲染；返回正文全文。run 消费完仍可 await 拿终值。"""
    renderer = StreamRenderer(
        show_tools=show_tools,
        show_role=show_role,
        typewriter=typewriter,
        text_delay=text_delay,
        reasoning_delay=reasoning_delay,
    )
    async for ev in run:
        renderer.feed(ev)
    renderer.close()
    return renderer.output
