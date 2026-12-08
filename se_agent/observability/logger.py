"""Logger 实现（对齐 TS src/observability/logger.ts）。"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional


_LEVELS = {"debug": 10, "info": 20, "warn": 30, "error": 40, "silent": 99}


class ConsoleLogger:
    """默认日志实现，按 AGENT_LOG_LEVEL 环境变量过滤（默认 info）。"""

    def __init__(self, level: Optional[str] = None) -> None:
        env = (os.environ.get("AGENT_LOG_LEVEL") or "").lower()
        self._threshold: int = _LEVELS.get(
            level or (_LEVELS.get(env, "info") if env else "info"), 20
        )

    def _log(self, level: str, msg: str, meta: Optional[Dict[str, Any]] = None) -> None:
        if _LEVELS[level] < self._threshold:
            return
        meta_str = ""
        if meta:
            try:
                meta_str = " " + json.dumps(meta, ensure_ascii=False, default=str)
            except Exception:
                meta_str = " " + str(meta)
        import datetime as _dt

        ts = _dt.datetime.now().isoformat()
        line = f"[{ts}] [{level.upper()}] {msg}{meta_str}"
        if level == "error":
            print(line)
        elif level == "warn":
            print(line)
        else:
            print(line)

    def debug(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None:
        self._log("debug", msg, meta)

    def info(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None:
        self._log("info", msg, meta)

    def warn(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None:
        self._log("warn", msg, meta)

    def error(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None:
        self._log("error", msg, meta)


class SilentLogger:
    """静默日志（示例/测试用）。"""

    def debug(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None: ...
    def info(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None: ...
    def warn(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None: ...
    def error(self, msg: str, meta: Optional[Dict[str, Any]] = None) -> None: ...


silentLogger = SilentLogger()
