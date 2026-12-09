"""foreign-agent：远程 Agent stub（对齐 TS src/tools/foreign-agent.ts）。

Python 侧没有原生 AgentClient 实现，这里提供 create_foreign_agent 工厂——
接受用户注入的 call_fn(url, input, opts) -> str，把远程 Agent 包装成 AnyAgent
（结构化子 Agent 协议：name + run），可进委派树 / create_agent_tool。
"""
from __future__ import annotations

from typing import Any, Callable, Optional
import uuid

from ..core.types.run import AgentRunResult, AnyAgent


def create_foreign_agent(
    *,
    name: str,
    url: str,
    call_fn: Callable[[str, str, Optional[dict]], Any],
    description: Optional[str] = None,
) -> AnyAgent:
    if not description:
        description = (
            f"远程 Agent 「{name}」（{url}）的本地代理。"
            f"传入任务描述，调用远程 Agent 并返回最终回答。"
        )

    class _RunHandle:
        def __init__(self, input: str, opts: Optional[dict] = None) -> None:
            self._input = input
            self._opts = opts or {}
            self._future = call_fn(url, input, self._opts)
            self.run_id = uuid.uuid4().hex

        def abort(self, reason: Optional[str] = None) -> None:
            pass

        def interrupt(self, reason: Optional[str] = None) -> None:
            pass

        def inject(self, content: Any) -> None:
            pass

        def resume(self, id: str, data: Any) -> None:
            pass

        def __await__(self):
            # await 契约与 SEAgent 一致：产出 AgentRunResult（create_agent_tool 等
            # 消费方读取 status / output），而非 call_fn 的裸返回值
            async def _wait():
                out = await self._future
                output = out if isinstance(out, str) else str(getattr(out, "output", out))
                return AgentRunResult(run_id=self.run_id, status="completed", steps=1, output=output)

            return _wait().__await__()

        def __aiter__(self):
            return self._iter()

        async def _iter(self):
            result = await self._future
            yield result

    class _Agent:
        run = staticmethod(lambda _input, _opts=None: _RunHandle(_input, _opts))

    a = _Agent()
    a.name = name
    a.url = url
    a.description = description
    return a
