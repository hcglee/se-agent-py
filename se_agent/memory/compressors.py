"""内置记忆压缩器（MemoryCompressor 参考实现，对齐 TS src/memory/compressors.ts）：
应用可用自定义压缩器替换（见 core/types/memory.py 端口契约）。
- TruncateCompressor：直接截断——保留最近 keep_recent 条，tool_call/tool_result
  配对不拆散（tool 消息永远跟随其 assistant(tool_calls) 进入保留区）；
- SummarizeCompressor：被压缩旧消息经 Model 产出结构化摘要注入历史开头；摘要失败
  降级为直接截断，不阻断本次 run。
"""
from __future__ import annotations

from typing import Any, List

from ..core.types.content import text_content_of
from ..core.types.memory import CompressionOutcome

SUMMARY_SYSTEM = (
    "你是对话摘要器。把下面的对话历史压缩为一段摘要，必须保留：用户提供的个人事实"
    "（姓名、编号、偏好等）、关键决定与数字、未完成的事项。直接输出摘要正文，"
    "不要任何前言或解释。"
)


def _cut_index(messages: List[Any], keep_recent: int) -> int:
    """切割点：保留最近 keep_recent 条；切割点落在 tool 结果上时左移，
    把它与其 assistant(tool_calls) 一起留在保留区。"""
    cut = len(messages) - keep_recent
    while cut > 0 and messages[cut].role == "tool":
        cut -= 1
    return cut


class TruncateCompressor:
    """直接截断——保留最近 keep_recent 条，tool 配对不拆散。"""

    def __init__(self, keep_recent: int = 4) -> None:
        self.keep_recent = keep_recent

    def compress(self, messages: List[Any], ctx: Any = None) -> CompressionOutcome:
        cut = _cut_index(messages, self.keep_recent)
        if cut <= 0:
            return CompressionOutcome(messages=messages)  # 无可压缩：返回原数组表示 no-op
        return CompressionOutcome(messages=messages[cut:])


class SummarizeCompressor:
    """被压缩旧消息经 Model 产出摘要注入历史开头；摘要失败降级为直接截断。"""

    def __init__(self, model: Any, keep_recent: int = 4) -> None:
        self.model = model
        self.keep_recent = keep_recent

    async def compress(self, messages: List[Any], ctx: Any = None) -> CompressionOutcome:
        cut = _cut_index(messages, self.keep_recent)
        if cut <= 0:
            return CompressionOutcome(messages=messages)
        old_part = messages[:cut]
        try:
            summary = await self._summarize(old_part)
            from ..core.types.llm import ChatMessage

            return CompressionOutcome(
                messages=[ChatMessage(role="user", content=f"[早前对话摘要]\n{summary}"), *messages[cut:]],
                summarized=True,
            )
        except Exception as e:  # noqa: BLE001
            # 摘要是优化不是正确性：失败降级为直接截断，不阻断本次 run
            logger = getattr(ctx, "logger", None) if ctx is not None else None
            if logger:
                try:
                    logger.warn("memory 摘要生成失败，降级为截断", {"error": str(e)})
                except Exception:  # noqa: BLE001
                    pass
            return CompressionOutcome(messages=messages[cut:])

    async def _summarize(self, old_part: List[Any]) -> str:
        transcript = "\n".join(f"{m.role}: {text_content_of(m.content)}" for m in old_part)
        res = await self.model.complete(
            {
                "messages": [
                    {"role": "system", "content": SUMMARY_SYSTEM},
                    {"role": "user", "content": transcript},
                ],
                "temperature": 0.2,
            }
        )
        msg = getattr(res, "message", res)
        return text_content_of(msg.content)
