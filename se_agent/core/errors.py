"""se-agent 错误体系（1:1 对齐 TS src/core/errors.ts）。"""
from __future__ import annotations

from typing import Any, Dict, Optional


class SEError(Exception):
    """se-agent 全部错误的基类。"""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.name: str = "SEError"
        self.message: str = message


class CancelledError(SEError):
    """运行被取消（外部 abort）。"""

    def __init__(self, reason: Optional[str] = None) -> None:
        super().__init__(reason or "运行已取消")
        self.name = "CancelledError"


class MaxStepsError(SEError):
    """超过最大步数仍未产出最终答案。"""

    def __init__(self, max_steps: int) -> None:
        super().__init__(f"超过最大步数 {max_steps}，任务未完成")
        self.name = "MaxStepsError"
        self.max_steps: int = max_steps


class ProtocolError(SEError):
    """Chat Completions 协议层错误（HTTP 状态/响应体不合法等）。"""

    def __init__(
        self,
        message: str,
        status: Optional[int] = None,
        body: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.name = "ProtocolError"
        self.status: Optional[int] = status
        self.body: Optional[str] = body


class PauseSignal(SEError):
    """内核内部信号：工具调用 ctx.suspend({ persist: true }) 持久化挂起时沿执行栈抛出，由执行器捕获转为挂起批次。"""

    def __init__(self, suspend_id: str) -> None:
        super().__init__(f"挂起（persist: {suspend_id}）")
        self.name = "PauseSignal"
        self.suspend_id: str = suspend_id


def to_error_summary(e: BaseException) -> Dict[str, Any]:
    """错误 → 可序列化摘要（失败事件统一载体）：保留协议层结构化信息（status/body），
    按状态码启发 retryable（429/5xx）。业务侧按字段分类展示（检查密钥/稍后重试/
    检查网络），无需解析 message 文本；跨 IPC/JSON 后字段完整。
    """
    status = getattr(e, "status", None) if isinstance(e, ProtocolError) else None
    body = getattr(e, "body", None) if isinstance(e, ProtocolError) else None
    retryable: Optional[bool] = None
    if status is not None:
        retryable = status == 429 or status >= 500
    out: Dict[str, Any] = {
        "name": getattr(e, "name", None) or type(e).__name__,
        "message": str(e),
    }
    if status is not None:
        out["status"] = status
    if retryable is not None:
        out["retryable"] = retryable
    if body:
        out["body"] = body[:500]
    return out


def is_abort_like(e: Any) -> bool:
    """判断异常是否为 Abort/Timeout 类（fetch 被信号中止、请求超时）。"""
    if not isinstance(e, BaseException):
        return False
    return getattr(e, "name", None) in ("AbortError", "TimeoutError") or type(e).__name__ in (
        "AbortError",
        "TimeoutError",
        "CancelledError",
        "asyncio.CancelledError",
    )
