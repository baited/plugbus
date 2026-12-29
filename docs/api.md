# API reference

All public names are importable from `plugbus`:

```python
from plugbus import (
    PluginManager, PluginFinder, PluginLocation,
    PluginAPI, PluginInfo, PluginDependency, LoadedPlugin,
    Version, compare_versions, latest,
    EventBus, Event,
    PluginError, PluginNotFoundError, PluginLoadError,
    PluginConflictError, PluginResolutionError,
)
```

(`LoadedPlugin` lives in `plugbus.manager`; import it as shown or from there.)

## Errors

- `PluginError` — base class.
- `PluginNotFoundError` — plugin/version not found, or not loaded.
- `PluginLoadError` — plugin failed to import/register.
- `PluginConflictError` — version/coexistence conflict.
- `PluginResolutionError` — missing/unsatisfied dependency.

---

## PluginManager

```python
PluginManager(
    finder: PluginFinder | None = None,
    *,
    bus: EventBus | None = None,
    auto_load: bool = False,
)
```

Creates a manager. `finder` defaults to an empty `PluginFinder`; `bus` defaults to
a new `EventBus`.

Properties/methods:

- `loaded` — `dict[str, LoadedPlugin]` copy of currently loaded plugins (by name).
- `discovered() -> list[PluginInfo]` — all plugins the finder found (deduped by
  `(name, version)`, later locations winning).
- `available(name: str | None = None) -> list[PluginInfo]` — discovered plugins,
  optionally filtered to a name, sorted by `(name, version string)`.
- `versions(name: str) -> list[str]` — version strings for a name (semantic sort).
- `find_one(name: str, version: str | None = None) -> PluginInfo | None` — first
  match for a name (optionally a specific version), else `None`.
- `get_capabilities(name: str) -> list[str]` — declared capabilities (or `[]`).
- `plugins_with_capability(capability: str) -> list[str]` — names declaring it.
- `is_loaded(name: str, version: str | None = None) -> bool` — whether loaded
  (optionally a specific version).
- `load(name: str, version: str | None = None, *, resolve_dependencies: bool = True) -> LoadedPlugin`
  — load one (highest version unless pinned) and its dependencies. Raises
  `PluginNotFoundError` / `PluginConflictError` / `PluginLoadError` /
  `PluginResolutionError`. Idempotent if the same version is loaded.
- `load_all(*, enabled_only: bool = True) -> list[LoadedPlugin]` — load the
  highest version of each enabled plugin, resolving dependencies and skipping
  (logging) any that can't be satisfied. Returns the successfully loaded list.
- `unload(name: str, *, version: str | None = None) -> None` — unload by name
  (optionally a specific version). Raises `PluginNotFoundError` if not loaded.
- `unload_all() -> None` — unload everything.
- `get_api(name: str) -> PluginAPI` — the API of a loaded plugin (raises if not loaded).
- `call(plugin: str, function: str, *args, **kwargs) -> Any` — call a function a
  plugin registered; returns its return value. Raises if not loaded/missing.
- `run_hook(name: str, *args, **kwargs) -> list[Any]` — run a hook across all
  loaded plugins; returns collected non-`None` results.

### LoadedPlugin

```python
@dataclass
class LoadedPlugin:
    info: PluginInfo
    module: Any
    api: PluginAPI
    unload: Callable[[], None] | None
```

---

## PluginFinder / PluginLocation

```python
PluginLocation(path: Path | None = None, module: str | None = None, name: str = "")
PluginLocation.from_path(path, name=None) -> PluginLocation
PluginLocation.from_module(module, name=None) -> PluginLocation
```

A location is either a directory path (must exist) or an importable module name.

```python
PluginFinder(locations: Iterable[PluginLocation | str | os.PathLike] = ())
```

- `add(location)` — append a location (str/path is treated as a path).
- `find_all() -> DiscoveryResult` — `.plugins` (list[PluginInfo]) and `.errors`
  (list[str], per-location failures).
- `find() -> list[PluginInfo]` — deduplicated by `(name, version)` (later locations
  override earlier ones for identical keys).
- `find_one(name, version=None) -> PluginInfo | None`
- `versions(name) -> list[PluginInfo]` — all entries for a name (may include
  multiple versions).
- `discover` internals handle `<name>.ini`, `<name>-<version>.ini`, standalone
  `.py` modules, and packages with `plugin.ini`.

`DiscoveryResult` has `.plugins` and `.errors`.

---

## PluginAPI

Passed to a plugin's entry point (`plugin(api)` / `setup(api)`).

Identity/properties: `plugin_name`, `plugin_version`.

Functions:

- `function(name=None)` — decorator registering a function (defaults to `__name__`).
- `register_function(name, func)` — register explicitly (raises `RuntimeError` if the API is closed).
- `get_function(name)` — retrieve (raises `KeyError` if missing).
- `function_names() -> list[str]`.

Hooks:

- `hook(name)` — decorator registering a hook implementation.
- `add_hook(name, func)` — register explicitly.
- `get_hooks(name) -> list[Callable]` — implementations for a hook.
- `hook_names() -> list[str]`.
- `run_hook(name, *args, parallel=None, **kwargs) -> list[Any]` — run this
  plugin's implementations (registration order for SYNC; completion order for
  THREAD/ASYNC, order not guaranteed). Always runs to completion (no
  fire-and-forget). `parallel` defaults to SYNC; see `ExecutionMode`.
- `subscribe(event, handler) -> unsubscribe` — subscribe; returns an unsubscribe callable.
- `publish(event, *args, parallel=SYNC, block=True, **kwargs) -> list[Any] | handle`
  — publish; returns results when blocking, otherwise a Future handle when
  `block=False`. See [Events](../events.md#parallel-execution-opt-in).

Cross-plugin and inspection (requires the manager, which is bound at load time):

- `call(plugin, function, *args, **kwargs) -> Any` — call another plugin's function.
- `get_info(plugin) -> PluginInfo | None` — discovered metadata (loaded or not).
- `get_loaded_info(plugin) -> PluginInfo | None` — metadata if loaded.
- `is_loaded(plugin) -> bool`.
- `loaded_plugins() -> list[str]`.
- `available_plugins() -> list[PluginInfo]`.
- `get_capabilities(plugin) -> list[str]`.
- `has_capability(plugin, capability) -> bool`.
- `plugins_with_capability(capability) -> list[str]`.

Lifecycle: `close()` — clears hooks/functions and marks the API closed (called on unload).

---

## PluginInfo / PluginDependency

```python
@dataclass(frozen=True)
class PluginDependency:
    name: str
    version: str | None = None      # constraint, e.g. ">=1.2"
    kind: str = "plugin"            # "plugin" | "pip"
    optional: bool = False
    def __str__(self) -> str: ...   # renders "name", "name>=1.2", or "pip:name"
```

```python
@dataclass(frozen=True)
class PluginInfo:
    name: str
    version: str
    description: str = ""
    author: str = ""
    entry_point: str | None = None
    dependencies: list[PluginDependency] = ...
    conflicts: list[str] = ...
    capabilities: list[str] = ...
    ini_path: str | None = None
    source: str | None = None
    enabled_by_default: bool = True
    @property
    def version_obj(self) -> Version: ...
```

---

## Version

```python
Version(raw: str)
```

- `raw: str`, `parsed: tuple[int, ...] | None`, `valid: bool`.
- Compares semantically (`1.10.0 > 1.9.0`), supports pre/post/dev releases;
  unparseable versions are invalid and sort last.
- `__lt__/__eq__/...` overloaded; supports being used as a sort key.

```python
compare_versions(a, b) -> int   # -1, 0, 1
latest(versions: Iterable[str | Version]) -> Version | None
```

`Version("1.0.0-alpha") < Version("1.0.0")`; `Version("1.0.0rc1") < Version("1.0.0")`.

---

## EventBus / Event

```python
EventBus(*, logger_: logging.Logger | None = None)
```

- `subscribe(event, handler) -> unsubscribe` — handler signature `(event, *args, **kwargs)`; may be sync or async.
- `unsubscribe(event, handler)`.
- `subscribe_all(handler) -> unsubscribe` — handler for every event (receives the event name as the first arg).
- `publish(event, *args, **kwargs) -> list[Any]` — run handlers (globals then
  specific), return non-`None` results. Blocking, inline, caller's thread.
- `subscriber_count(event=None) -> int`.
- `clear()`.

Exceptions from handlers are logged and treated as `None` (they don't abort the
event). Async handlers run per-event via a new event loop; not meant to be called
from within a running loop.

```python
@dataclass
class Event:
    name: str
    data: dict[str, Any] = field(default_factory=dict)
```

(`Event` is a lightweight value object; handlers currently receive the event name
string plus args rather than an `Event` instance.)

---

## Central bus accessors (`plugbus.events`, exported from `plugbus`)

- `set_bus(bus: EventBus | None) -> EventBus | None` — install (or clear with
  `None`) the process-wide default bus and **return it** (the argument, or
  `None` if cleared), so `bus = set_bus(EventBus())` works.
- `get_bus() -> EventBus | None` — return the default bus, or `None` if none has
  been set. Does **not** create a bus.
- `get_or_create_bus() -> EventBus` — return the default bus, creating and
  setting one if none exists.

These are thread-safe and module-level (process-wide). See
[Events](events.md#central-bus-optional) for usage.

## Central manager accessors (`plugbus.manager`, exported from `plugbus`)

Mirror the bus accessors for the plugin manager:

- `set_manager(manager: PluginManager | None) -> PluginManager | None` — install
  (or clear with `None`) the process-wide default manager and **return it** (the
  argument, or `None` if cleared), so `mgr = set_manager(PluginManager(...))`
  works.
- `get_manager() -> PluginManager | None` — return the default manager, or
  `None` if none has been set. Does **not** create one.
- `get_or_create_manager() -> PluginManager` — return the default manager,
  creating and setting one (with a default finder/bus) if none exists.

Thread-safe and module-level. Note: a manager created via
`get_or_create_manager()` has no plugin locations by default, so you'd typically
`set_manager(PluginManager(PluginFinder([...])))` or point the default's finder
at your plugin directories before loading.

---

## Typing protocols (`plugbus.typings`)

The public classes also have structural `typing.Protocol` definitions in
`plugbus.typings` (exported as `plugbus.typings` and as named protocol objects):

`PluginManagerLike`, `PluginFinderLike`, `PluginLocationLike`, `PluginAPILike`,
`EventBusLike`, `PluginInfoLike`, `PluginDependencyLike`, `LoadedPluginLike`,
`VersionLike`, plus `DiscoveryResultLike`.

Use them to annotate consumers against the interface (or for `isinstance` checks —
they are `runtime_checkable`):

```python
from plugbus.typings import PluginManagerLike

def run(mgr: PluginManagerLike) -> None:
    mgr.load_all()
```

These are typing-only constructs; the concrete classes remain the real runtime
types and satisfy the protocols structurally.

---

## Resources (`plugbus.resources`)

Plugins (and the host) can read non-Python data files bundled inside a plugin's
Python package using :mod:`importlib.resources` under the hood, so it works with
zip imports and PyInstaller-frozen apps.

```python
from plugbus import resources, read_resource, resource_path, ResourceNotFoundError

# plugin: a loaded name, PluginInfo, LoadedPlugin, module name, or module object
with resources("greeter", "data", "logo.png", binary=True) as fh:
    data = fh.read()

text = read_resource("greeter", "data", "config.json")       # str
raw = read_resource("greeter", "data", "bin.dat", binary=True)  # bytes

path = resource_path("greeter", "data", "logo.png")  # str path or None if not a real file
```

- `resources(plugin, *parts, manager=None, binary=False, encoding="utf-8")` — open a
  file-like object. `binary=True` → binary mode (`encoding` ignored). Otherwise
  text mode using `encoding`, which defaults to `"utf-8"`. Pass
  `encoding=PLATFORM_DEFAULT` to use the platform/interpreter default encoding
  (`locale.getpreferredencoding(False)`) instead.
- `read_resource(plugin, *parts, manager=None, binary=False, encoding="utf-8")` —
  return contents (`str` or `bytes`); same `binary`/`encoding` semantics.
- `resource_path(plugin, *parts, manager=None) -> str | None` — filesystem path
  when available, else `None` (use the file-like API then).
- `ResourceNotFoundError` (subclass of `ImportError`) when the plugin or resource
  is missing.
- `PLATFORM_DEFAULT` — sentinel meaning "use the platform default encoding".

`plugin` may be a loaded plugin name, a `PluginInfo`, a `LoadedPlugin`, an
importable module name string, or an imported module object. Pass `manager=` when
referring to a loaded plugin by name so the manager's loaded module is used.
Resources must live inside an importable package/module (loose folder data via
`PluginInfo.source` is not supported here).

On the plugin API itself, `api.read_resource(*parts, binary=False, encoding="utf-8")`
and `api.resource(*parts, binary=False, encoding="utf-8")` read resources relative
to the **current** plugin's package and accept the same `encoding`/`PLATFORM_DEFAULT`
options.

### PyInstaller / packaging note

Prefer the file-like API (`resources`/`read_resource`) over filesystem paths: it
works when data is inside the bundle or a zip. For PyInstaller, ensure plugin
packages and their data files are included (e.g. `--add-data`/hooks or bundling
plugins as data), since plugbus imports plugin modules dynamically and PyInstaller
can't see those imports automatically. See the PyInstaller note in
[tools.md / core-concepts](core-concepts.md).

---

## Constants

- `PLUGIN_LOADED = "plugin_loaded"` — published after a plugin loads (with `plugin`, `version`, `api`).
- `PLUGIN_UNLOADED = "plugin_unloaded"` — published after unload (`plugin`, `version`).
- `PLUGIN_ERROR = "plugin_error"` — published when a load fails (`plugin`, `error`).