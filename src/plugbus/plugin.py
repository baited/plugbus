"""Plugin metadata models and the plugin API contract."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from .events import EventBus
from .versioning import Version

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PluginDependency:
    """A dependency declared by a plugin.

    ``name`` may be a plugin name (without version); when ``version`` is given
    it is a constraint of the form ``>=1.2`` / ``==1.0`` / ``!=1.1`` etc.
    ``pip`` marks the entry as a Python package requirement instead of a plugin.
    """

    name: str
    version: str | None = None
    kind: str = "plugin"  # "plugin" | "pip"
    optional: bool = False

    def __str__(self) -> str:
        if self.kind == "pip":
            return f"pip:{self.name}"
        return self.name if self.version is None else f"{self.name}{self.version}"


@dataclass(frozen=True)
class PluginInfo:
    """Everything known about a plugin before (or without) loading it."""

    name: str
    version: str
    description: str = ""
    author: str = ""
    entry_point: str | None = None  # module[:attr] or package import path
    dependencies: list[PluginDependency] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)  # e.g. "disk", "network"
    ini_path: str | None = None
    source: str | None = None  # location the plugin was found in
    enabled_by_default: bool = True

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Plugin name must not be empty")

    @property
    def version_obj(self) -> Version:
        return Version(self.version)

    def satisfies(self, other: PluginInfo) -> bool:
        """True when this plugin info describes the same plugin version."""
        return self.name == other.name and self.version == other.version


@runtime_checkable
class Plugin(Protocol):
    """Contract implemented by plugin modules/packages.

    A plugin may implement any of these hooks; missing ones are skipped.
    """

    def name(self) -> str: ...

    def version(self) -> str: ...

    def load(self, api: "PluginAPI") -> None: ...

    def unload(self) -> None: ...


# Hooks a plugin can register for. Plugins receive a ``PluginAPI`` in ``load``.
PLUGIN_LOADED = "plugin_loaded"
PLUGIN_UNLOADED = "plugin_unloaded"
PLUGIN_ERROR = "plugin_error"


class PluginAPI:
    """The surface exposed to plugins while they are loaded.

    Plugins use this to register hooks, subscribe to events and expose
    functions that other plugins (or the host) can call.
    """

    def __init__(
        self,
        bus: EventBus,
        *,
        plugin_name: str,
        plugin_version: str,
        manager: Any | None = None,
        plugin_module: Any | None = None,
    ) -> None:
        self._bus = bus
        self._plugin_name = plugin_name
        self._plugin_version = plugin_version
        self._manager = manager
        self._plugin_module = plugin_module
        self._hooks: dict[str, list[Callable[..., Any]]] = {}
        self._functions: dict[str, Callable[..., Any]] = {}
        self._unsubscribers: list[Callable[[], None]] = []
        self._closed = False

    @property
    def plugin_name(self) -> str:
        return self._plugin_name

    @property
    def plugin_version(self) -> str:
        return self._plugin_version

    # -- hooks ----------------------------------------------------------
    def hook(self, name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register ``func`` as a hook implementation for ``name``.

        All implementations for a hook run (in registration order) by
        :meth:`run_hook`; their return values are collected.
        """

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self._hooks.setdefault(name, []).append(func)
            return func

        return decorator

    def add_hook(self, name: str, func: Callable[..., Any]) -> None:
        self._hooks.setdefault(name, []).append(func)

    def get_hooks(self, name: str) -> list[Callable[..., Any]]:
        return list(self._hooks.get(name, []))

    def hook_names(self) -> list[str]:
        return sorted(self._hooks)

    def run_hook(
        self,
        name: str,
        *args: Any,
        parallel: Any = None,
        **kwargs: Any,
    ) -> list[Any]:
        """Run every implementation of hook ``name`` and return their results.

        Arguments are forwarded to each implementation. Hooks are value-returning
        and always run to completion (no fire-and-forget).

        ``parallel`` controls execution; it defaults to sequential (SYNC):
          - SYNC (default): run in registration order; results in that order.
          - THREAD: run concurrently via a thread pool; completion order.
          - ASYNC: run concurrently via asyncio; completion order.
        In parallel modes the order of results/calls is **not guaranteed**.

        Exceptions are logged and skipped so a single misbehaving hook cannot
        break the caller. Returns the list of non-``None`` return values.
        """
        from .typings import ExecutionMode

        mode = ExecutionMode(parallel) if parallel is not None else ExecutionMode.SYNC
        funcs = list(self._hooks.get(name, []))

        if mode is ExecutionMode.SYNC:
            results: list[Any] = []
            for func in funcs:
                try:
                    value = func(*args, **kwargs)
                except Exception:
                    logger.exception("hook %s implementation %s failed", name, getattr(func, "__qualname__", func))
                    continue
                if value is not None:
                    results.append(value)
            return results

        if mode is ExecutionMode.THREAD:
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=min(32, max(1, len(funcs)))) as pool:
                futures = [pool.submit(self._run_hook_one, func, name, args, kwargs) for func in funcs]
                results = []
                for fut in futures:
                    value = fut.result()
                    if value is not None:
                        results.append(value)
                return results

        # ASYNC: run concurrently on a dedicated loop via the event bus helpers.
        from .events import EventBus

        return EventBus._run_async_parallel(funcs, name, args, kwargs)

    @staticmethod
    def _run_hook_one(func: Callable[..., Any], name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
        try:
            return func(*args, **kwargs)
        except Exception:
            logger.exception("hook %s implementation %s failed", name, getattr(func, "__qualname__", func))
            return None

    # -- cross-plugin functions -----------------------------------------
    def call(self, plugin: str, function: str, *args: Any, **kwargs: Any) -> Any:
        """Call a function registered by another (or this) plugin.

        Forwards positional and keyword arguments unchanged and returns the
        target function's return value. Raises ``PluginNotFoundError`` if the
        target plugin is not loaded (or has no such function).
        """
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot call other plugins")
        return self._manager.call(plugin, function, *args, **kwargs)

    # -- inspecting other plugins ---------------------------------------
    def get_info(self, plugin: str) -> PluginInfo | None:
        """Return metadata for a discovered plugin (``None`` if unknown).

        Works whether or not the plugin is currently loaded. The returned
        :class:`~plugbus.plugin.PluginInfo` includes name, version, description,
        dependencies, conflicts, and entry point.
        """
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot inspect plugins")
        return self._manager.find_one(plugin)

    def get_loaded_info(self, plugin: str) -> PluginInfo | None:
        """Return metadata for a loaded plugin, or ``None`` if it isn't loaded."""
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot inspect plugins")
        loaded = self._manager.loaded.get(plugin)
        return loaded.info if loaded else None

    def get_capabilities(self, plugin: str) -> list[str]:
        """Return the capability tags a discovered plugin declares (e.g. ``disk``, ``network``).

        Empty list if the plugin declares none or is unknown.
        """
        info = self.get_info(plugin)
        return list(info.capabilities) if info else []

    def has_capability(self, plugin: str, capability: str) -> bool:
        """Return ``True`` if the discovered plugin declares ``capability``."""
        return capability.strip().lower() in self.get_capabilities(plugin)

    def plugins_with_capability(self, capability: str) -> list[str]:
        """Names of all discovered plugins declaring ``capability``."""
        cap = capability.strip().lower()
        return sorted(
            info.name for info in self.available_plugins() if cap in info.capabilities
        )

    # -- resources ------------------------------------------------------
    def resource(self, *parts: str, binary: bool = False):
        """Open a bundled resource inside this plugin's package.

        Returns a file-like object (text unless ``binary=True``). Uses
        ``importlib.resources`` so it works when packaged/frozen.
        """
        from .resources import resources as _resources

        if self._plugin_module is None:
            raise RuntimeError("plugin module is not bound to this API")
        return _resources(self._plugin_module, *parts, binary=binary)

    def read_resource(self, *parts: str, binary: bool = False):
        """Read a bundled resource inside this plugin's package; returns str/bytes."""
        with self.resource(*parts, binary=binary) as fh:
            return fh.read()

    def is_loaded(self, plugin: str) -> bool:
        """Return ``True`` if a plugin with that name is currently loaded."""
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot inspect plugins")
        return self._manager.is_loaded(plugin)

    def loaded_plugins(self) -> list[str]:
        """Names of all currently loaded plugins."""
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot inspect plugins")
        return sorted(self._manager.loaded)

    def available_plugins(self) -> list[PluginInfo]:
        """Metadata for every discovered plugin (loaded or not)."""
        if self._manager is None:
            raise RuntimeError("plugin API has no manager bound; cannot inspect plugins")
        return self._manager.available()

    # -- functions ------------------------------------------------------
    def function(self, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register ``func`` under ``name`` (defaults to its ``__name__``)."""

        def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
            self.register_function(name or func.__name__, func)
            return func

        return decorator

    def register_function(self, name: str, func: Callable[..., Any]) -> None:
        if self._closed:
            raise RuntimeError("plugin API is closed")
        self._functions[name] = func

    def get_function(self, name: str) -> Callable[..., Any]:
        return self._functions[name]

    def function_names(self) -> list[str]:
        return sorted(self._functions)

    # -- events ---------------------------------------------------------
    def subscribe(self, event: str, handler: Callable[..., Any]) -> Callable[..., Any]:
        if self._closed:
            raise RuntimeError("plugin API is closed")
        unsubscribe = self._bus.subscribe(event, handler)
        # Track it so unloading this plugin can remove the handler from the bus.
        self._unsubscribers.append(unsubscribe)
        return unsubscribe

    def publish(self, event: str, *args: Any, **kwargs: Any) -> list[Any]:
        return self._bus.publish(event, *args, **kwargs)

    # -- lifecycle ------------------------------------------------------
    def close(self) -> None:
        """Unsubscribe from the bus and forget hooks/functions. Called on unload.

        Removes any handlers the plugin registered via :meth:`subscribe` so it
        no longer receives events after unloading. Idempotent.
        """
        if self._closed:
            return
        unsubscribers, self._unsubscribers = self._unsubscribers, []
        for unsubscribe in unsubscribers:
            try:
                unsubscribe()
            except Exception:
                logger.exception("failed to unsubscribe plugin %s", self._plugin_name)
        self._hooks.clear()
        self._functions.clear()
        self._closed = True

    def __repr__(self) -> str:
        return f"<PluginAPI {self._plugin_name} {self._plugin_version}>"