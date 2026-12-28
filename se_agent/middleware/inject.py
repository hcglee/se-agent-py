"""prompt 注入助手（对齐 TS src/middleware/inject.ts）。"""
from __future__ import annotations

from typing import Any, List, Optional

from ..core.types.llm import ChatMessage


def append_to_system(request: Any, text: str) -> Any:
    """追加文本到请求的 system 消息（无 system 或 content 非字符串则在开头补一条 system）。"""
    messages: List[ChatMessage] = list(request.messages)
    idx = next((i for i, m in enumerate(messages) if m.role == "system"), -1)
    if idx >= 0 and isinstance(messages[idx].content, str):
        m = messages[idx]
        new_content = f"{m.content}{text}"
        messages[idx] = ChatMessage(role="system", content=new_content)
        request.messages = messages
        return request
    new_sys = ChatMessage(role="system", content=text)
    request.messages = [new_sys, *messages]
    return request


def append_unique_to_system(request: Any, text: str, marker: Optional[str] = None) -> Any:
    """幂等版 append_to_system：以 marker（默认取 text 首行前 32 字符）判重，已存在则跳过。

    重试型中间件（Retry）重复执行内层、或同源多次注入时，避免 system 出现重复段落。
    """
    marker = marker or text.split("\n", 1)[0][:32]
    messages: List[ChatMessage] = list(request.messages)
    idx = next((i for i, m in enumerate(messages) if m.role == "system"), -1)
    if idx >= 0 and isinstance(messages[idx].content, str) and marker in messages[idx].content:
        return request
    return append_to_system(request, text)


def once_per_run(run_id: str, last: dict) -> bool:
    """一次性注入守卫：同一 run 只注入一次。"""
    if last.get("run_id") == run_id:
        return False
    last["run_id"] = run_id
    return True


def inject_after_system(request: Any, history: List[ChatMessage]) -> Any:
    """历史消息注入：垫在 system 之后、其余消息之前。"""
    if not history:
        return request
    messages = list(request.messages)
    idx = next((i for i, m in enumerate(messages) if m.role == "system"), -1)
    at = idx + 1 if idx >= 0 else 0
    for i, h in enumerate(history):
        messages.insert(at + i, h)
    request.messages = messages
    return request
