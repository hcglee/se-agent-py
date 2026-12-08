"""TraceRecorder 实现（对齐 TS src/observability/trace-recorder.ts）。"""
from __future__ import annotations

import json
import os
import time
from typing import Any, List, Optional

from ..core.types.events import SEEvent
from ..observability.event_bus import EventBusImpl


def _event_to_dict(ev: SEEvent) -> dict:
    d: dict = {
        "ts": ev.ts,
        "run_id": ev.run_id,
        "parent_run_id": ev.parent_run_id,
        "agent_name": ev.agent_name,
        "session_id": ev.session_id,
        "type": ev.type,
    }
    # 把子类额外字段（非 base）也带进来
    for k, v in ev.__dict__.items():
        if k in d:
            continue
        if k.startswith("_"):
            continue
        try:
            json.dumps(v)
            d[k] = v
        except Exception:
            d[k] = repr(v)
    return d


class TraceRecorder:
    """按 attach 的总线收集全部事件，可 dump 为 JSON。"""

    def __init__(self) -> None:
        self._events: List[SEEvent] = []
        self._unsubscribe: Optional[Any] = None

    def attach(self, bus: EventBusImpl) -> Any:
        if self._unsubscribe:
            self._unsubscribe()
        self._unsubscribe = bus.on_any(lambda e: self._events.append(e))
        return self._unsubscribe

    def all(self) -> List[SEEvent]:
        return list(self._events)

    def dump(self, file_path: str) -> None:
        os.makedirs(os.path.dirname(file_path) or ".", exist_ok=True)
        events_dicts = [_event_to_dict(e) for e in self._events]
        payload = {
            "recordedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "count": len(self._events),
            "events": events_dicts,
        }
        try:
            json_text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        except Exception:
            json_text = json.dumps(
                {"recordedAt": payload["recordedAt"], "count": payload["count"], "note": "部分事件不可序列化"},
                ensure_ascii=False,
                indent=2,
            )
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(json_text)
