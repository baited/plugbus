"""A simple in-process publish/subscribe event system."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Module-level default bus. It is None until set_bus()/get_bus() creates one;
# creating a bus is opt-in so importing this module has no side effects.
_default_bus: EventBus | None = None
_default_bus_lock = threading.Lock()


def set_bus(bus: EventBus | None) -> None:
    """Set the process-wide default event bus (or ``None`` to clear it).

    After this, :func:`get_bus` returns the given bus until it is changed or
    cleared. Pass ``None`` to remove the default (subsequent :func:`get_bus`
    returns ``None`` until a new bus is set or created).
    """
    global _default_bus
    with _default_bus_lock:
        _default_bus = bus


def get_bus() -> EventBus | None:
    """Return the process-wide default event bus, or ``None`` if none has been set.

    This does **not** create a bus. Use :func:`get_or_create_bus` if you want an
    auto-created default. To install a bus, call :func:`set_bus`.
    """
    with _default_bus_lock:
        return _default_bus


def get_or_create_bus() -> EventBus:
    """Return the process-wide default bus, creating and setting one if needed."""
    global _default_bus
    with _default_bus_lock:
        if _default_bus is None:
            _default_bus = EventBus()
        return _default_bus


class EventBus:
    """A synchronous, thread-safe publish/subscribe bus.

    Subscribers may be ``sync`` or ``async``. ``publish`` is synchronous: it
    awaits coroutine subscribers before returning so callers never lose an
    event.
    """

    def __init__(self, *, logger_: logging.Logger | None = None) -> None:
        self._logger = logger_ or logger
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[Callable[..., Any]]] = {}
        self._all: list[Callable[..., Any]] = []

    def subscribe(self, event: str, handler: Callable[..., Any]) -> Callable[..., Any]:
        """Register ``handler`` for ``event`` and return an unsubscribe callable."""
        with self._lock:
            handlers = self._subscribers.setdefault(event, [])
            handlers.append(handler)
        self._logger.debug("subscribed %s to %s", getattr(handler, "__qualname__", handler), event)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._subscribers.get(event, []):
                    self._subscribers[event].remove(handler)

        return unsubscribe

    def unsubscribe(self, event: str, handler: Callable[..., Any]) -> None:
        with self._lock:
            handlers = self._subscribers.get(event, [])
            if handler in handlers:
                handlers.remove(handler)

    def subscribe_all(self, handler: Callable[..., Any]) -> Callable[..., Any]:
        """Register ``handler`` for every event (with the event name as ``event``)."""
        with self._lock:
            if handler not in self._all:
                self._all.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._all:
                    self._all.remove(handler)

        return unsubscribe

    def publish(self, event: str, *args: Any, **kwargs: Any) -> list[Any]:
        """Publish ``event`` and return the list of handler results."""
        with self._lock:
            handlers = list(self._subscribers.get(event, []))
            all_handlers = list(self._all)
        results: list[Any] = []
        for handler in all_handlers:
            self._call(handler, event, *args, **kwargs)
        for handler in handlers:
            result = self._call(handler, event, *args, **kwargs)
            if result is not None:
                results.append(result)
        return results

    def _call(self, handler: Callable[..., Any], event: str, *args: Any, **kwargs: Any) -> Any:
        try:
            import inspect

            if inspect.iscoroutinefunction(handler):
                import asyncio

                return asyncio.run(_run_coroutine(handler, event, *args, **kwargs))
            return handler(event, *args, **kwargs)
        except Exception:
            self._logger.exception("handler %s failed for event %s", getattr(handler, "__qualname__", handler), event)
            return None

    def clear(self) -> None:
        with self._lock:
            self._subscribers.clear()
            self._all.clear()

    def subscriber_count(self, event: str | None = None) -> int:
        with self._lock:
            if event is None:
                return sum(len(h) for h in self._subscribers.values()) + len(self._all)
            return len(self._subscribers.get(event, []))


async def _run_coroutine(handler: Callable[..., Any], event: str, *args: Any, **kwargs: Any) -> Any:
    try:
        return await handler(event, *args, **kwargs)
    except Exception:
        logger.exception("async handler %s failed for event %s", getattr(handler, "__qualname__", handler), event)
        return None


@dataclass
class Event:
    """A published event; handlers receive this as the first argument."""

    name: str
    data: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]