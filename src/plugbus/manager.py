"""Runtime plugin management: discovery, loading, unloading, dependencies.

The :class:`PluginManager` owns an :class:`~plugbus.events.EventBus`, resolves
dependencies before loading, enforces version conflicts, and keeps a registry
of loaded plugins. Loading a single plugin is transactional: if it fails, it
is not left loaded. ``load_all`` skips plugins whose dependencies cannot be
satisfied rather than aborting the whole batch.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .events import EventBus
from .finder import PluginFinder
from .plugin import PLUGIN_ERROR, PLUGIN_LOADED, PLUGIN_UNLOADED, PluginAPI, PluginInfo
from .versioning import Version, compare_versions

logger = logging.getLogger(__name__)


class PluginError(Exception):
    """Base class for plugin manager errors."""


class PluginNotFoundError(PluginError):
    pass


class PluginLoadError(PluginError):
    pass


class PluginConflictError(PluginError):
    pass


class PluginResolutionError(PluginError):
    pass


@dataclass
class LoadedPlugin:
    info: PluginInfo
    module: Any
    api: PluginAPI
    unload: Callable[[], None] | None = None


# Module-level default manager. It is None until set_manager()/get_or_create_manager
# creates one; creating a manager is opt-in so importing this module has no side effects.
_default_manager: PluginManager | None = None
_default_manager_lock = threading.Lock()


def set_manager(manager: PluginManager | None) -> PluginManager | None:
    """Set the process-wide default plugin manager (or ``None`` to clear it).

    Returns the manager that is now set (the argument, or ``None`` if cleared),
    so ``mgr = set_manager(PluginManager(...))`` works. :func:`get_manager`
    returns the same object until it is changed or cleared. Pass ``None`` to
    remove the default.
    """
    global _default_manager
    with _default_manager_lock:
        _default_manager = manager
        return _default_manager


def get_manager() -> PluginManager | None:
    """Return the process-wide default plugin manager, or ``None`` if none set.

    This does **not** create a manager. Use :func:`get_or_create_manager` to get
    an auto-created default. To install a manager, call :func:`set_manager`.
    """
    with _default_manager_lock:
        return _default_manager


def get_or_create_manager() -> PluginManager:
    """Return the process-wide default manager, creating and setting one if needed."""
    global _default_manager
    with _default_manager_lock:
        if _default_manager is None:
            _default_manager = PluginManager()
        return _default_manager


def _resolve_entry_point(module: Any, entry_point: str | None) -> Callable[..., Any]:
    """Resolve a ``module[:callable]`` entry point to a callable.

    ``module`` is the base plugin module. Forms:
      * ``pkg``            -> ``pkg.plugin`` (or ``pkg.setup``)
      * ``pkg:sub``        -> ``pkg.sub.plugin`` (or ``pkg.sub.setup``)
      * ``pkg:sub:helper`` -> ``pkg.sub.helper``
      * ``pkg:mod:attr``   -> ``pkg.mod.attr`` (dotted callables supported)

    Submodules are imported on demand, so the target need not be imported yet.
    """
    if not entry_point:
        entry_point = f"{getattr(module, '__name__', '')}:plugin"
    segments = entry_point.split(":")
    if len(segments) == 1:
        module_name, attr = segments[0], "plugin"
    elif len(segments) == 2:
        module_name, attr = segments
    else:
        # Last segment is the callable; the rest is the module path.
        attr = segments[-1]
        module_name = ".".join(segments[:-1])

    def _walk(root: Any, path: str) -> Any:
        obj: Any = root
        for part in path.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                return None
        return obj

    base_name = getattr(module, "__name__", None)
    if module_name == base_name:
        root = module
    else:
        # Import the named module (which may be a submodule of the base package).
        root = importlib.import_module(module_name)

    func = _walk(root, attr)
    if callable(func):
        return func
    if "." not in attr and not callable(func):
        # ``pkg:sub`` (or a dotted module path) naming a submodule: use that
        # submodule's default entry point, whether or not it's imported.
        try:
            submodule = importlib.import_module(f"{root.__name__}.{attr}")
        except ImportError:
            submodule = None
        if submodule is not None:
            func = _walk(submodule, "plugin") or getattr(submodule, "setup", None)
    if func is None and attr == "plugin":
        # Conventional ``setup(api)`` fallback on the resolved module.
        func = getattr(root, "setup", None)
    if not callable(func):
        raise AttributeError(f"{entry_point!r} resolved to no callable")
    return func


class PluginManager:
    """Discover, load and unload plugins at runtime."""

    def __init__(
        self,
        finder: PluginFinder | None = None,
        *,
        bus: EventBus | None = None,
        auto_load: bool = False,
    ) -> None:
        self.finder = finder or PluginFinder()
        self.bus = bus or EventBus()
        self._loaded: dict[str, LoadedPlugin] = {}
        self._auto_load = auto_load

    # -- discovery ------------------------------------------------------
    @property
    def loaded(self) -> dict[str, LoadedPlugin]:
        """Map plugin name -> :class:`LoadedPlugin`."""
        return dict(self._loaded)

    def discovered(self) -> list[PluginInfo]:
        return self.finder.find()

    def available(self, name: str | None = None) -> list[PluginInfo]:
        infos = self.discovered()
        if name is not None:
            infos = [i for i in infos if i.name == name]
        return sorted(infos, key=lambda i: (i.name, Version(i.version).raw))

    def versions(self, name: str) -> list[str]:
        return sorted({i.version for i in self.discovered() if i.name == name}, key=Version)

    def find_one(self, name: str, version: str | None = None) -> PluginInfo | None:
        """Return metadata for a discovered plugin, or ``None`` if not found."""
        for info in self.available(name):
            if version is not None and info.version != version:
                continue
            return info
        return None

    def get_capabilities(self, name: str) -> list[str]:
        """Capabilities a discovered plugin declares (empty if unknown/none)."""
        info = self.find_one(name)
        return list(info.capabilities) if info else []

    def plugins_with_capability(self, capability: str) -> list[str]:
        """Names of all discovered plugins declaring ``capability``."""
        cap = capability.strip().lower()
        return sorted(i.name for i in self.available() if cap in i.capabilities)

    # -- loading --------------------------------------------------------
    def load(
        self,
        name: str,
        version: str | None = None,
        *,
        resolve_dependencies: bool = True,
    ) -> LoadedPlugin:
        """Load a plugin (and its dependencies) by name, optionally pinned."""
        candidates = self.available(name)
        if not candidates:
            raise PluginNotFoundError(f"Plugin {name!r} not found; available: {[i.name for i in self.discovered()]}")
        if version is not None:
            match = [c for c in candidates if c.version == version]
            if not match:
                raise PluginNotFoundError(f"Plugin {name!r} version {version!r} not found; have {[c.version for c in candidates]}")
            candidate = match[0]
        else:
            candidate = max(candidates, key=lambda i: Version(i.version))

        if candidate.name in self._loaded:
            loaded = self._loaded[candidate.name]
            if loaded.info.version == candidate.version:
                logger.debug("plugin %s %s already loaded", candidate.name, candidate.version)
                return loaded
            raise PluginConflictError(
                f"Plugin {candidate.name} {loaded.info.version} is already loaded; "
                f"cannot load {candidate.version} simultaneously"
            )

        if candidate.name in self._loaded:
            loaded = self._loaded[candidate.name]
            if loaded.info.version == candidate.version:
                logger.debug("plugin %s %s already loaded", candidate.name, candidate.version)
                return loaded
            raise PluginConflictError(
                f"Plugin {candidate.name} {loaded.info.version} is already loaded; "
                f"cannot load {candidate.version} simultaneously"
            )

        # Transactional: if anything below fails, roll back any plugins that were
        # loaded as part of this call so a failed load leaves no partial state.
        before = set(self._loaded)
        try:
            if resolve_dependencies:
                self._resolve_and_load(candidate)
            return self._load_one(candidate)
        except Exception:
            for name in list(self._loaded):
                if name not in before:
                    try:
                        self._unload_one(self._loaded[name])
                    except Exception:  # noqa: BLE001 - best-effort rollback
                        logger.exception("failed to roll back plugin %s during rollback", name)
            raise

    def load_all(self, *, enabled_only: bool = True) -> list[LoadedPlugin]:
        """Load all known plugins, respecting dependencies and conflicts.

        For each plugin name, only the highest available version is considered
        (lower versions of the same name are ignored). Plugins whose
        dependencies/conflicts cannot be satisfied are skipped.
        """
        candidates = [i for i in self.discovered() if not enabled_only or i.enabled_by_default]
        # Keep the highest version per plugin name.
        highest: dict[str, PluginInfo] = {}
        for info in candidates:
            current = highest.get(info.name)
            if current is None or Version(info.version) > Version(current.version):
                highest[info.name] = info
        ordered = sorted(highest.values(), key=lambda i: i.name)
        loaded: list[LoadedPlugin] = []
        skipped: list[str] = []
        for info in ordered:
            if info.name in self._loaded:
                continue
            if not self._deps_satisfied(info):
                # Try to pull in missing dependencies (they may be discovered
                # but not yet loaded); re-check after resolving.
                try:
                    self._resolve_and_load(info)
                except PluginError:
                    skipped.append(f"{info.name} {info.version}")
                    continue
            try:
                loaded.append(self._load_one(info))
            except PluginError as exc:
                skipped.append(f"{info.name} {info.version}: {exc}")
        for item in skipped:
            logger.warning("skipping plugin: %s", item)
        return loaded

    def unload(self, name: str, *, version: str | None = None) -> None:
        """Unload a plugin by name (optionally a specific version)."""
        loaded = self._loaded.get(name)
        if loaded is None:
            raise PluginNotFoundError(f"Plugin {name!r} is not loaded")
        if version is not None and loaded.info.version != version:
            raise PluginNotFoundError(f"Plugin {name!r} {version} is not loaded (loaded {loaded.info.version})")
        self._unload_one(loaded)

    def unload_all(self) -> None:
        for name in list(self._loaded):
            self._unload_one(self._loaded[name])

    def is_loaded(self, name: str, version: str | None = None) -> bool:
        loaded = self._loaded.get(name)
        if loaded is None:
            return False
        return version is None or loaded.info.version == version

    def get_api(self, name: str) -> PluginAPI:
        if name not in self._loaded:
            raise PluginNotFoundError(f"Plugin {name!r} is not loaded")
        return self._loaded[name].api

    def call(self, plugin: str, function: str, *args: Any, **kwargs: Any) -> Any:
        """Call a function registered by a plugin."""
        api = self.get_api(plugin)
        return api.get_function(function)(*args, **kwargs)

    def run_hook(self, name: str, *args: Any, parallel: Any = None, **kwargs: Any) -> list[Any]:
        """Run hook ``name`` across every loaded plugin.

        All implementations run and their non-``None`` return values are
        collected. ``parallel`` defaults to sequential (SYNC); see
        ``PluginAPI.run_hook`` for ``THREAD``/``ASYNC`` (order not guaranteed in
        parallel modes).
        """
        if parallel is None:
            # Sequential: run each plugin's hooks in registration order and
            # flatten in per-plugin and cross-plugin order.
            results: list[Any] = []
            for loaded in self._loaded.values():
                results.extend(loaded.api.run_hook(name, *args, parallel=None, **kwargs))
            return results
        # Parallel: collect the hooks and run them together so parallel
        # mode actually overlaps them (not one chunk per plugin). Hooks must
        # NOT be invoked here -- run each exactly once below.
        from .events import run_callables_in_parallel
        from .typings import ExecutionMode

        plugins = list(self._loaded.values())
        mode = ExecutionMode(parallel)
        all_hooks: list[Callable[..., Any]] = []
        for loaded in plugins:
            all_hooks.extend(loaded.api.get_hooks(name))
        if not all_hooks:
            return []
        return run_callables_in_parallel(all_hooks, mode, *args, **kwargs)

    # -- internals ------------------------------------------------------
    def _resolve_and_load(
        self,
        info: PluginInfo,
        _resolving: list[str] | None = None,
    ) -> None:
        """Load dependencies (recursively) that are not loaded yet, checking conflicts.

        Detects dependency cycles via ``_resolving``. Selects a dependency version
        that satisfies the constraint and does not conflict with already-loaded
        plugins. Raises on missing/unsatisfied deps or cycles.
        """
        if _resolving is None:
            _resolving = []
        if info.name in _resolving:
            cycle = " -> ".join(_resolving + [info.name])
            raise PluginResolutionError(f"Circular dependency detected: {cycle}")
        _resolving = _resolving + [info.name]

        self._check_conflicts(info)
        for dep in info.dependencies:
            if dep.kind == "pip":
                # Python packages are not installed automatically. A pip dependency
                # that has not been provided is an error, not a silent skip.
                if not self._pip_available(dep.name):
                    raise PluginResolutionError(
                        f"Plugin {info.name} requires Python package {dep.name!r} "
                        f"(constraint {dep.version or 'any'}), which is not installed. "
                        "Install it manually; plugbus does not auto-install pip dependencies."
                    )
                continue
            dep_infos = [i for i in self.discovered() if i.name == dep.name]
            if not dep_infos:
                raise PluginResolutionError(f"Plugin {info.name} depends on missing plugin {dep}")
            if dep.version is not None:
                matches = [i for i in dep_infos if self._satisfies(i.version, dep.version)]
            else:
                matches = dep_infos
            if not matches:
                have = [i.version for i in dep_infos]
                raise PluginResolutionError(
                    f"Plugin {info.name} requires {dep}, but available versions are {have}"
                )
            # Prefer an already-loaded version if it satisfies; else pick a version
            # that does not conflict with anything currently loaded.
            chosen = None
            for candidate in matches:
                if candidate.name in self._loaded and candidate.version == self._loaded[candidate.name].info.version:
                    chosen = candidate
                    break
            if chosen is None:
                for candidate in sorted(matches, key=lambda i: Version(i.version), reverse=True):
                    if self._would_conflict(candidate.name, exclude={info.name}):
                        continue
                    chosen = candidate
                    break
            if chosen is None:
                raise PluginResolutionError(
                    f"Plugin {info.name} has no version of {dep.name} that satisfies "
                    f"{dep.version or 'any'} without conflicting with loaded plugins"
                )
            if chosen.name not in self._loaded:
                self._resolve_and_load(chosen, _resolving)
                self._load_one(chosen)

    def _pip_available(self, package_name: str) -> bool:
        """Return True if a Python package is importable (installed)."""
        import importlib.util

        # Package names may use hyphens; import names often use underscores.
        candidates = [package_name, package_name.replace("-", "_")]
        for cand in candidates:
            try:
                if importlib.util.find_spec(cand) is not None:
                    return True
            except (ImportError, ValueError, ModuleNotFoundError):
                continue
        return False

    def _would_conflict(self, name: str, exclude: set[str] | None = None) -> bool:
        """Return True if a plugin ``name`` conflicts with any loaded plugin."""
        exclude = exclude or set()
        info = next((i for i in self.discovered() if i.name == name), None)
        if info is None:
            return False
        for other_name in info.conflicts:
            if other_name in exclude:
                continue
            if other_name in self._loaded:
                return True
        return False

    def _check_conflicts(self, info: PluginInfo) -> None:
        for other_name in info.conflicts:
            if other_name in self._loaded:
                raise PluginConflictError(
                    f"Plugin {info.name} {info.version} conflicts with loaded plugin {other_name} "
                    f"{self._loaded[other_name].info.version}"
                )

    def _deps_satisfied(self, info: PluginInfo) -> bool:
        for dep in info.dependencies:
            if dep.kind == "pip":
                continue
            if dep.name not in self._loaded:
                return False
            if dep.version is not None and not self._satisfies(self._loaded[dep.name].info.version, dep.version):
                return False
        return True

    @staticmethod
    def _satisfies(version: str, constraint: str) -> bool:
        constraint = constraint.strip()
        # Tilde (compatible release): ~=X.Y or ~=X.Y.Z
        #   ~=X.Y   -> >=X.Y, ==X.*
        #   ~=X.Y.Z -> >=X.Y.Z, ==X.Y.*
        if constraint.startswith("~="):
            wanted = constraint[2:].strip()
            wparts = [int(p) for p in wanted.split(".") if p.isdigit()]
            if len(wparts) < 2:
                return compare_versions(version, wanted) >= 0
            # release components of the actual version (leading numerics)
            actual_release = [int(p) for p in Version(version).raw.split("-")[0].split("+")[0].split(".") if p.isdigit()]
            if compare_versions(version, wanted) < 0:
                return False
            if len(wparts) >= 3:
                prefix = wparts[:2]  # ==X.Y.*
            else:
                prefix = wparts[:1]  # ==X.*
            return actual_release[: len(prefix)] == prefix
        for op in (">=", "<=", "==", "!=", ">", "<"):
            if op in constraint:
                wanted = constraint.split(op, 1)[1].strip()
                actual = Version(version)
                target = Version(wanted)
                if op == "==":
                    return actual == target
                if op == "!=":
                    return actual != target
                if op == ">=":
                    return compare_versions(version, wanted) >= 0
                if op == "<=":
                    return compare_versions(version, wanted) <= 0
                if op == ">":
                    return compare_versions(version, wanted) > 0
                if op == "<":
                    return compare_versions(version, wanted) < 0
        return Version(version) == Version(constraint)

    def _load_one(self, info: PluginInfo) -> LoadedPlugin:
        logger.info("loading plugin %s %s from %s", info.name, info.version, info.source)
        try:
            module = self._import_plugin(info)
            api = PluginAPI(
                self.bus,
                plugin_name=info.name,
                plugin_version=info.version,
                manager=self,
                plugin_module=module,
            )
            # Honor the callable named by entry_point (module:callable,
            # defaulting to plugin/setup), not just the module.
            entry = _resolve_entry_point(module, info.entry_point)
            entry(api)
            loaded = LoadedPlugin(info=info, module=module, api=api)
            self._loaded[info.name] = loaded
            self.bus.publish(PLUGIN_LOADED, plugin=info.name, version=info.version, api=api)
            logger.info("loaded plugin %s %s", info.name, info.version)
            return loaded
        except Exception as exc:
            logger.exception("failed to load plugin %s %s", info.name, info.version)
            self.bus.publish(PLUGIN_ERROR, plugin=info.name, error=repr(exc))
            raise PluginLoadError(f"Failed to load plugin {info.name} {info.version}: {exc}") from exc

    def _unload_one(self, loaded: LoadedPlugin) -> None:
        info = loaded.info
        logger.info("unloading plugin %s %s", info.name, info.version)
        try:
            unload = getattr(loaded.module, "unload", None)
            if unload is not None:
                unload(loaded.api)
        except Exception:
            logger.exception("plugin %s unload hook failed", info.name)
        finally:
            loaded.api.close()
            self._loaded.pop(info.name, None)
            self.bus.publish(PLUGIN_UNLOADED, plugin=info.name, version=info.version)

    @staticmethod
    def _import_plugin(info: PluginInfo) -> Any:
        source = Path(info.source or "")
        # Make the plugin's own directory importable first so submodule entry
        # points (e.g. ``pkg.sub``) can be resolved.
        if source and str(source) not in sys.path:
            sys.path.insert(0, str(source))
        if info.entry_point:
            module_name = info.entry_point.split(":")[0]
            try:
                spec = importlib.util.find_spec(module_name)
            except (ImportError, ValueError, AttributeError):
                # A submodule whose parent package isn't importable yet.
                spec = None
            if spec is None:
                # The ini may live next to the module but not be importable by name.
                if source and str(source) not in sys.path:
                    sys.path.insert(0, str(source))
                try:
                    spec = importlib.util.find_spec(module_name)
                except (ImportError, ValueError, AttributeError):
                    spec = None
            if spec is None:
                raise ImportError(f"Cannot import plugin module {module_name!r} (from {info.entry_point})")
            return importlib.import_module(module_name)
        # Fall back to the source directory (directory or package name).
        module_name = info.name
        spec = importlib.util.find_spec(module_name)
        if spec is None:
            # Try the parent of the ini file as a package-less location.
            parent = source.parent if source.is_dir() else source
            if str(parent) not in sys.path:
                sys.path.insert(0, str(parent))
            spec = importlib.util.find_spec(module_name)
        if spec is None:
            raise ImportError(f"Cannot import plugin module {module_name!r}")
        return importlib.import_module(module_name)