"""EventBus 实现（对齐 TS src/observability/event-bus.ts）。"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Set

from ..core.types.events import SEEvent
from ..core.types.observability import Logger


Handler = Callable[[SEEvent], None]


class EventBusImpl:
    """同步事件总线。单个 handler 异常被捕获，绝不打断主循环。"""

    def __init__(self, logger: Optional[Logger] = None) -> None:
        self._typed: Dict[str, Set[Handler]] = {}
        self._class_typed: Dict[type, Set[Handler]] = {}
        self._any: Set[Handler] = set()
        self._logger = logger

    def emit(self, event: SEEvent) -> None:
        handlers = self._typed.get(event.type)
        if handlers:
            for h in list(handlers):
                self._safe_call(h, event)
        for event_class, handlers in list(self._class_typed.items()):
            if isinstance(event, event_class):
                for h in list(handlers):
                    self._safe_call(h, event)
        for h in list(self._any):
            self._safe_call(h, event)

    def on(self, event_type: Any, handler: Optional[Handler] = None) -> Callable[[], None]:
        """Subscribe by event class or by the legacy event-name string.

        ``bus.on(ToolCallCompletedEvent, handler)`` uses ``isinstance`` matching
        for the supplied class and its subclasses.
        """
        if isinstance(event_type, type) and issubclass(event_type, SEEvent):
            if handler is None:
                raise TypeError("handler is required when subscribing by event class")
            handlers = self._class_typed.setdefault(event_type, set())
            handlers.add(handler)

            def unsubscribe() -> None:
                handlers.discard(handler)
                if not handlers:
                    self._class_typed.pop(event_type, None)

            return unsubscribe

        if not isinstance(event_type, str):
            raise TypeError("event_type must be an SEEvent subclass or event name")
        if handler is None:
            raise TypeError("handler is required")
        handlers = self._typed.setdefault(event_type, set())
        handlers.add(handler)

        def unsubscribe() -> None:
            handlers.discard(handler)

        return unsubscribe

    def on_any(self, handler: Handler) -> Callable[[], None]:
        self._any.add(handler)

        def unsubscribe() -> None:
            self._any.discard(handler)

        return unsubscribe

    def _safe_call(self, h: Handler, event: SEEvent) -> None:
        try:
            h(event)
        except Exception as e:  # noqa: BLE001
            if self._logger:
                try:
                    self._logger.error(
                        "事件处理器异常（已隔离，不影响主循环）",
                        {"eventType": event.type, "error": str(e)},
                    )
                except Exception:
                    pass
