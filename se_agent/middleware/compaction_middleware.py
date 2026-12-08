"""CompactionMiddleware（对齐 TS src/middleware/compaction-middleware.ts）：循环内压缩
中间件（薄内核参考实现）——请求视图级上下文压缩：只在 on_llm_call 前段改写
scope.request.messages，state.messages 与持久化不受影响（LangGraph trim/summarize 同语义：
模型"看见"的窗口被压缩，真实历史完整保留）。

触发：估算 token 超过 maxInputTokens。两个机制按序生效，都保证 tool_call/tool_result
配对不拆散：
1. 轮边界裁剪（跨 run 注入历史场景）：只在 user 消息处切割——tool 消息必然与发起它的
   assistant(toolCalls) 处于同一轮内，user 边界整轮同弃绝不拆配对；保底窗（keepRecent 条）
   外的历史被裁掉，可选 summarize 生成摘要替代（"[历史摘要]"）
2. 老工具结果收缩（纯 ReAct 循环场景）：轮边界裁剪后仍超预算时，把最近 keepRecent 条
   之外的老 tool 消息内容替换为占位符——消息全保留、只缩内容，配对天然安全

与记忆中间件组合：记忆历史在请求层注入，本中间件应排在数组更靠内（更晚执行），
压缩"注入历史后的完整请求视图"。
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, List, Optional

from ..core.types.content import text_content_of

# 老工具结果收缩占位符前缀（幂等：已收缩的消息不再重复收缩）
SHRUNK_MARK = "[工具结果已压缩"


def estimate_tokens_of(messages: List[Any]) -> int:
    """默认 token 估算：按字符类别启发式（CJK ≈0.6 token/字、其余 ≈0.25 token/字符 +
    每条消息开销；不精确，只为阈值触发；精确预算用自定义 estimateTokens）。"""
    cjk = 0
    other = 0

    def count(s: str) -> None:
        nonlocal cjk, other
        for ch in s:
            if "\u3000" <= ch <= "\uffef":
                cjk += 1
            else:
                other += 1

    for m in messages:
        count(text_content_of(getattr(m, "content", None)))
        for c in getattr(m, "tool_calls", None) or []:
            args = c.get("arguments", "") if isinstance(c, dict) else getattr(c, "arguments", "")
            name = c.get("name", "") if isinstance(c, dict) else getattr(c, "name", "")
            count((args or "") + (name or ""))
    import math

    return math.ceil(cjk * 0.6 + other * 0.25 + len(messages) * 4)


class CompactionMiddleware:
    name = "compaction"

    def __init__(self, options: Optional[Dict[str, Any]] = None) -> None:
        options = options or {}
        self._max = options.get("maxInputTokens", 24000)
        self._keep = max(2, options.get("keepRecent", 12))
        self._summarize: Optional[Callable[..., Any]] = options.get("summarize")
        self._estimate: Callable[[List[Any]], int] = options.get("estimateTokens") or estimate_tokens_of

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        messages = list(scope.request.messages)
        if self._estimate(messages) <= self._max:
            await next()
            return
        # 头部 system 块（连续 system 消息）整体保留
        sys_end = 0
        while sys_end < len(messages) and getattr(messages[sys_end], "role", None) == "system":
            sys_end += 1
        head = messages[:sys_end]

        def fits(from_idx: int, msgs: Optional[List[Any]] = None) -> bool:
            base = msgs if msgs is not None else messages
            return self._estimate(head + base[from_idx:]) <= self._max

        work = messages
        changed = False

        # 机制 1：轮边界裁剪（只在 user 消息处切割，整轮同弃）
        user_idxs = [i for i in range(sys_end, len(messages)) if getattr(messages[i], "role", None) == "user"]
        if user_idxs:
            boundary = max(sys_end, len(messages) - self._keep)
            boundary = min([b for b in [boundary] + [i for i in user_idxs if i <= boundary]])
            # 保底窗仍超预算：从更老的轮起逐轮丢弃（boundary 上移）直到进预算或无可再丢
            if not fits(boundary):
                for idx in user_idxs:
                    if idx <= boundary:
                        continue
                    boundary = idx
                    if fits(idx):
                        break
            dropped = messages[sys_end:boundary]
            if dropped:
                compacted = list(head)
                summary = ""
                if self._summarize is not None:
                    summary = await _maybe_await(self._summarize(dropped)) or ""
                if summary:
                    from ..core.types.llm import ChatMessage

                    compacted.append(ChatMessage(role="user", content=f"[历史摘要] {summary}"))
                compacted.extend(messages[boundary:])
                work = compacted
                changed = True

        # 机制 2：老工具结果收缩（对裁剪后的视图再查一次；消息全保留、只缩内容 → 配对天然安全）
        if self._estimate(work) > self._max:
            shrink_from = max(0, len(work) - self._keep)
            shrunk = []
            for i, m in enumerate(work):
                content = getattr(m, "content", None)
                if (
                    i < shrink_from
                    and getattr(m, "role", None) == "tool"
                    and isinstance(content, str)
                    and len(content) > 0
                    and not content.startswith(SHRUNK_MARK)
                ):
                    changed = True
                    shrunk.append(_clone_with_content(m, f"{SHRUNK_MARK}（原 {len(content)} 字符）"))
                else:
                    shrunk.append(m)
            work = shrunk

        if changed:
            scope.request.messages = work
        await next()


def _clone_with_content(m: Any, content: str) -> Any:
    dump = getattr(m, "model_dump", None)
    if callable(dump):
        data = dump(exclude={"id": True} if False else None)
        from ..core.types.llm import ChatMessage

        return ChatMessage.model_validate({**data, "content": content})
    if isinstance(m, dict):
        return {**m, "content": content}
    return m


async def _maybe_await(v: Any) -> Any:
    if asyncio.iscoroutine(v) or hasattr(v, "__await__"):
        return await v
    return v
