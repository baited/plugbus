"""A simple in-process publish/subscribe event system.

Handlers may be sync or async. By default ``publish`` runs handlers sequentially
in the caller's thread (registration order) and returns their non-``None``
results. Opt into concurrent execution with ``parallel=ExecutionMode.THREAD`` or
``ExecutionMode.ASYNC`` (order not guaranteed) and fire-and-forget with
``block=False`` (returns a handle immediately).

See ``plugbus.typings.ExecutionMode``.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, TypeVar, Union

from .typings import ExecutionMode

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Result of a publish: a list when blocking, otherwise a handle the caller can
# ignore or await (a concurrent.futures.Future) to collect results/errors.
PublishHandle = Union[list[Any], Future[list[Any]]]

# Bound for the thread pool used by THREAD-mode publishes / hooks.
_MAX_WORKERS = 32

# Module-level default bus. It is None until set_bus()/get_bus() creates one;
# creating a bus is opt-in so importing this module has no side effects.
_default_bus: EventBus | None = None
_default_bus_lock = threading.Lock()

# Dedicated background loop used by ExecutionMode.ASYNC (created lazily).
_async_loop: Any | None = None


def set_bus(bus: EventBus | None) -> EventBus | None:
    """Set the process-wide default event bus (or ``None`` to clear it).

    Returns the bus that is now set (the argument, or ``None`` if cleared), so
    ``bus = set_bus(EventBus())`` works. :func:`get_bus` returns the same object
    until it is changed or cleared. Pass ``None`` to remove the default.
    """
    global _default_bus
    with _default_bus_lock:
        _default_bus = bus
        return _default_bus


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


def _get_async_loop() -> Any:
    """Return a dedicated background event loop (created lazily)."""
    global _async_loop
    loop = _async_loop
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        _async_loop = loop

        def _run() -> None:
            try:
                loop.run_forever()
            finally:
                loop.close()

        threading.Thread(target=_run, name="plugbus-async", daemon=True).start()
    return loop


def _safe_call(fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    try:
        return fn(*args, **kwargs)
    except Exception:
        logger.exception("callable %s failed", getattr(fn, "__qualname__", fn))
        return None


def run_callables_in_parallel(
    callables: list[Callable[..., Any]],
    mode: ExecutionMode,
    *args: Any,
    **kwargs: Any,
) -> list[Any]:
    """Run each callable with ``(*args, **kwargs)`` in the given mode.

    Returns non-``None`` results. SYNC order is call order; THREAD/ASYNC order
    is completion order and is **not guaranteed**. Exceptions are logged and
    treated as ``None``.
    """
    mode = ExecutionMode(mode)

    if mode is ExecutionMode.SYNC:
        results: list[Any] = []
        for fn in callables:
            try:
                value = fn(*args, **kwargs)
            except Exception:
                logger.exception("callable %s failed", getattr(fn, "__qualname__", fn))
                continue
            if value is not None:
                results.append(value)
        return results

    if mode is ExecutionMode.THREAD:
        with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, max(1, len(callables)))) as pool:
            futures = [pool.submit(_safe_call, fn, args, kwargs) for fn in callables]
            results = []
            for fut in futures:
                value = fut.result()
                if value is not None:
                    results.append(value)
            return results

    # ASYNC
    loop = _get_async_loop()

    async def _run(fn: Callable[..., Any]) -> Any:
        try:
            if inspect.iscoroutinefunction(fn):
                return await fn(*args, **kwargs)
            return await asyncio.to_thread(fn, *args, **kwargs)
        except Exception:
            logger.exception("callable %s failed", getattr(fn, "__qualname__", fn))
            return None

    async def _gather() -> list[Any]:
        results = await asyncio.gather(*(_run(fn) for fn in callables))
        return [r for r in results if r is not None]

    afut = asyncio.run_coroutine_threadsafe(_gather(), loop)
    return afut.result()


class EventBus:
    """A synchronous, thread-safe publish/subscribe bus.

    Subscribers may be ``sync`` or ``async``. By default ``publish`` runs
    handlers sequentially in the caller's thread (registration order) and returns
    their non-``None`` results. Use the keyword-only ``parallel`` /
    ``block`` options for concurrent execution and fire-and-forget.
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

    def publish(
        self,
        event: str,
        *args: Any,
        parallel: ExecutionMode | str = ExecutionMode.SYNC,
        block: bool = True,
        **kwargs: Any,
    ) -> PublishHandle:
        """Publish ``event`` and return handler results (or a handle).

        By default handlers run sequentially in the caller's thread in
        registration order (SYNC) and the list of non-``None`` results is
        returned. ``parallel`` may be ``ExecutionMode.THREAD`` or
        ``ExecutionMode.ASYNC`` to run handlers concurrently; those modes use
        completion order and do **not** guarantee order.

        If ``block`` is ``False``, handlers are started and a
        ``concurrent.futures.Future`` (THREAD) or asyncio handle (ASYNC) is
        returned immediately; the caller may ignore it or await it to collect
        results/errors. ``block=False`` with SYNC is treated as THREAD.

        Exceptions raised by individual handlers are logged and treated as
        ``None`` (they do not propagate and do not abort other handlers).
        """
        mode = parallel if isinstance(parallel, ExecutionMode) else ExecutionMode(parallel)
        if mode is ExecutionMode.SYNC and not block:
            mode = ExecutionMode.THREAD  # fire-and-forget needs parallelism

        with self._lock:
            handlers = list(self._subscribers.get(event, []))
            all_handlers = list(self._all)
        # Order: global handlers first, then event-specific (matches prior behavior).
        ordered = all_handlers + handlers

        if mode is ExecutionMode.SYNC:
            results = [r for r in (self._call(h, event, *args, **kwargs) for h in ordered) if r is not None]
            return results

        if block:
            if mode is ExecutionMode.ASYNC:
                loop = _get_async_loop()

                async def _gather() -> list[Any]:
                    return await run_callables_in_parallel_async(ordered, event, args, kwargs)

                return asyncio.run_coroutine_threadsafe(_gather(), loop).result()
            # THREAD: parallel, wait, completion order.
            with ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, max(1, len(ordered)))) as pool:
                futures = [pool.submit(self._call, h, event, *args, **kwargs) for h in ordered]
                results = []
                for fut in futures:
                    try:
                        value = fut.result()
                    except Exception:  # _call already swallows; safety net
                        value = None
                    if value is not None:
                        results.append(value)
                return results

        # fire-and-forget: start and return a handle immediately
        if mode is ExecutionMode.ASYNC:
            return self._spawn_async(ordered, event, args, kwargs)
        # THREAD fire-and-forget: dispatch all handlers concurrently (one
        # future per handler) so they overlap instead of running one at a time.
        pool = ThreadPoolExecutor(max_workers=min(_MAX_WORKERS, max(1, len(ordered))), thread_name_prefix="plugbus-publish")
        futures = [pool.submit(self._call, h, event, *args, **kwargs) for h in ordered]

        def _collect() -> list[Any]:
            results = []
            for fut in futures:
                value = fut.result()
                if value is not None:
                    results.append(value)
            return results

        future: Future[list[Any]] = Future()

        def _runner() -> None:
            try:
                future.set_result(_collect())
            except BaseException as exc:  # noqa: BLE001
                if not future.done():
                    future.set_exception(exc)

        pool.submit(_runner)
        return future

    # -- ASYNC helpers --------------------------------------------------
    @staticmethod
    def _run_async_parallel(
        ordered: list[Callable[..., Any]],
        event: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> list[Any]:
        return run_callables_in_parallel(ordered, ExecutionMode.ASYNC, *args, **kwargs)

    @staticmethod
    def _spawn_async(
        ordered: list[Callable[..., Any]],
        event: str,
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
    ) -> Future[list[Any]]:
        loop = _get_async_loop()

        async def _gather() -> list[Any]:
            results = await run_callables_in_parallel_async(ordered, event, args, kwargs)
            return results

        return asyncio.run_coroutine_threadsafe(_gather(), loop)

    def _call(self, handler: Callable[..., Any], event: str, *args: Any, **kwargs: Any) -> Any:
        try:
            if inspect.iscoroutinefunction(handler):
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


async def run_callables_in_parallel_async(
    ordered: list[Callable[..., Any]],
    event: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> list[Any]:
    """Async helper: run handlers concurrently; return non-None results."""

    async def _run_one(handler: Callable[..., Any]) -> Any:
        try:
            if inspect.iscoroutinefunction(handler):
                return await handler(event, *args, **kwargs)
            return await asyncio.to_thread(handler, event, *args, **kwargs)
        except Exception:
            logger.exception("handler %s failed for event %s", getattr(handler, "__qualname__", handler), event)
            return None

    results = await asyncio.gather(*(_run_one(h) for h in ordered))
    return [r for r in results if r is not None]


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