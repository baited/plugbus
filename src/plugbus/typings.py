"""Typing protocols for plugbus public classes.

This module defines :class:`typing.Protocol` descriptions of the public classes so
consumers can type-annotate against the interface without importing (or depending
on) concrete implementations, and so implementations can be checked structurally.

These are typing-only constructs: they have no runtime behavior. The concrete
classes (``PluginManager``, ``PluginFinder``, ``PluginAPI``, ``EventBus``,
``PluginInfo``, ``PluginDependency``, ``Version``, ``Event``, ``LoadedPlugin``,
``PluginLocation``) remain the real, importable types.

The protocols describe the public surface (constructor plus public methods and
properties). They are intentionally structural: any object providing the
described members satisfies the protocol for type-checking purposes.
"""

from __future__ import annotations

import enum
from concurrent.futures import Future
from typing import Any, Callable, Iterable, Literal, Protocol, Union, runtime_checkable

from .versioning import Version


class ExecutionMode(str, enum.Enum):
    """How hook/event methods are executed.

    - SYNC: sequential, in the caller's thread, order preserved (default).
    - THREAD: parallel via a thread pool; order NOT guaranteed.
    - ASYNC: parallel via asyncio; order NOT guaranteed.
    """

    SYNC = "sync"
    THREAD = "thread"
    ASYNC = "async"

    @classmethod
    def _missing_(cls, value: object):  # type: ignore[override]
        # Allow coercion from plain strings like "sync"/"thread"/"async".
        if isinstance(value, str):
            lowered = value.strip().lower()
            for member in cls:
                if member.value == lowered or member.name.lower() == lowered:
                    return member
        return None


# ---------------------------------------------------------------------------
# Data models (structural protocols; the dataclasses satisfy these)
# ---------------------------------------------------------------------------
@runtime_checkable
class PluginDependencyLike(Protocol):
    name: str
    version: str | None
    kind: str
    optional: bool

    def __str__(self) -> str: ...


@runtime_checkable
class PluginInfoLike(Protocol):
    name: str
    version: str
    description: str
    author: str
    entry_point: str | None
    dependencies: list[PluginDependencyLike]
    conflicts: list[str]
    capabilities: list[str]
    ini_path: str | None
    source: str | None
    enabled_by_default: bool

    @property
    def version_obj(self) -> Version: ...


# ---------------------------------------------------------------------------
# Event bus
# ---------------------------------------------------------------------------
EventHandler = Callable[..., Any]
Unsubscribe = Callable[[], None]
# A publish returns results when blocking, otherwise a future handle.
PublishHandle = Union[list[Any], "Future[list[Any]]"]


@runtime_checkable
class EventBusLike(Protocol):
    def subscribe(self, event: str, handler: EventHandler) -> Unsubscribe: ...
    def unsubscribe(self, event: str, handler: EventHandler) -> None: ...
    def subscribe_all(self, handler: EventHandler) -> Unsubscribe: ...
    def publish(
        self,
        event: str,
        *args: Any,
        parallel: ExecutionMode | str = ExecutionMode.SYNC,
        block: bool = True,
        **kwargs: Any,
    ) -> PublishHandle: ...
    def subscriber_count(self, event: str | None = None) -> int: ...
    def clear(self) -> None: ...


# ---------------------------------------------------------------------------
# Plugin API (exposed to plugin code)
# ---------------------------------------------------------------------------
@runtime_checkable
class PluginAPILike(Protocol):
    plugin_name: str
    plugin_version: str

    def function(self, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]: ...
    def register_function(self, name: str, func: Callable[..., Any]) -> None: ...
    def get_function(self, name: str) -> Callable[..., Any]: ...
    def function_names(self) -> list[str]: ...

    def hook(self, name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]: ...
    def add_hook(self, name: str, func: Callable[..., Any]) -> None: ...
    def get_hooks(self, name: str) -> list[Callable[..., Any]]: ...
    def hook_names(self) -> list[str]: ...
    def run_hook(self, name: str, *args: Any, parallel: ExecutionMode | str | None = None, **kwargs: Any) -> list[Any]: ...

    def subscribe(self, event: str, handler: EventHandler) -> Unsubscribe: ...
    def publish(self, event: str, *args: Any, **kwargs: Any) -> list[Any]: ...

    def call(self, plugin: str, function: str, *args: Any, **kwargs: Any) -> Any: ...
    def get_info(self, plugin: str) -> PluginInfoLike | None: ...
    def get_loaded_info(self, plugin: str) -> PluginInfoLike | None: ...
    def is_loaded(self, plugin: str) -> bool: ...
    def loaded_plugins(self) -> list[str]: ...
    def available_plugins(self) -> list[PluginInfoLike]: ...
    def get_capabilities(self, plugin: str) -> list[str]: ...
    def has_capability(self, plugin: str, capability: str) -> bool: ...
    def plugins_with_capability(self, capability: str) -> list[str]: ...

    def close(self) -> None: ...


# ---------------------------------------------------------------------------
# Manager / finder / locations
# ---------------------------------------------------------------------------
@runtime_checkable
class PluginLocationLike(Protocol):
    path: Any | None
    module: str | None
    name: str

    @classmethod
    def from_path(cls, path: Any, name: str | None = None) -> PluginLocationLike: ...
    @classmethod
    def from_module(cls, module: str, name: str | None = None) -> PluginLocationLike: ...


@runtime_checkable
class DiscoveryResultLike(Protocol):
    plugins: list[PluginInfoLike]
    errors: list[str]


@runtime_checkable
class PluginFinderLike(Protocol):
    locations: list[PluginLocationLike]

    def add(self, location: PluginLocationLike | str) -> None: ...
    def find_all(self) -> DiscoveryResultLike: ...
    def find(self) -> list[PluginInfoLike]: ...
    def find_one(self, name: str, version: str | None = None) -> PluginInfoLike | None: ...
    def versions(self, name: str) -> list[PluginInfoLike]: ...


@runtime_checkable
class LoadedPluginLike(Protocol):
    info: PluginInfoLike
    module: Any
    api: PluginAPILike
    unload: Callable[[], None] | None


@runtime_checkable
class PluginManagerLike(Protocol):
    @property
    def loaded(self) -> dict[str, LoadedPluginLike]: ...

    def discovered(self) -> list[PluginInfoLike]: ...
    def available(self, name: str | None = None) -> list[PluginInfoLike]: ...
    def versions(self, name: str) -> list[str]: ...
    def find_one(self, name: str, version: str | None = None) -> PluginInfoLike | None: ...
    def get_capabilities(self, name: str) -> list[str]: ...
    def plugins_with_capability(self, capability: str) -> list[str]: ...
    def is_loaded(self, name: str, version: str | None = None) -> bool: ...
    def load(
        self, name: str, version: str | None = None, *, resolve_dependencies: bool = True
    ) -> LoadedPluginLike: ...
    def load_all(self, *, enabled_only: bool = True) -> list[LoadedPluginLike]: ...
    def unload(self, name: str, *, version: str | None = None) -> None: ...
    def unload_all(self) -> None: ...
    def get_api(self, name: str) -> PluginAPILike: ...
    def call(self, plugin: str, function: str, *args: Any, **kwargs: Any) -> Any: ...
    def run_hook(self, name: str, *args: Any, parallel: ExecutionMode | str | None = None, **kwargs: Any) -> list[Any]: ...


# ---------------------------------------------------------------------------
# Version
# ---------------------------------------------------------------------------
@runtime_checkable
class VersionLike(Protocol):
    raw: str
    parsed: tuple[int, ...] | None
    valid: bool

    def __str__(self) -> str: ...
    def __eq__(self, other: object) -> bool: ...
    def __lt__(self, other: object) -> bool: ...