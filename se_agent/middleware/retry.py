"""RetryMiddleware（对齐 TS src/middleware/retry.ts）：内置重试中间件——指数退避，
仅对网络类错误/429/5xx 重试，取消错误不重试。"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from ..core.errors import CancelledError, ProtocolError


def _is_retryable(e: BaseException) -> bool:
    if isinstance(e, CancelledError) or isinstance(e, asyncio.CancelledError):
        return False
    if isinstance(e, ProtocolError) and e.status is not None:
        return e.status == 429 or e.status >= 500
    # 通用对象上的 status 属性（协议层错误带 HTTP 状态码）
    status = getattr(e, "status", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    # 网络层失败（连接拒绝/DNS/超时包装）：不能对一切 TypeError 重试——编程 bug 也抛 TypeError
    name = type(e).__name__
    if name in ("TypeError",) and any(k in str(e).lower() for k in ("fetch", "network", "connect")):
        return True
    if name in ("ConnectError", "ConnectTimeout", "ReadTimeout", "RemoteProtocolError", "TimeoutError"):
        return True
    return False


class RetryMiddleware:
    name = "retry"

    def __init__(self, opts: Optional[Dict[str, Any]] = None) -> None:
        opts = opts or {}
        self._max_retries = opts.get("maxRetries", 2)
        self._backoff_ms = opts.get("backoffMs", 300)

    async def on_llm_call(self, scope: Any, next: Any) -> None:
        attempt = 0
        while True:
            try:
                scope.error = None
                await next()
                return
            except BaseException as e:  # noqa: BLE001
                if attempt >= self._max_retries or not _is_retryable(e):
                    raise
                scope.error = e
                attempt += 1
                await asyncio.sleep(self._backoff_ms * (2 ** (attempt - 1)) / 1000)
