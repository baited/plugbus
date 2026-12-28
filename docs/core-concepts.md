# Core concepts

## Locations and discovery

A `PluginFinder` is configured with zero or more `PluginLocation`s:

- `PluginLocation.from_path(path)` — a directory scanned for plugin INI files and
  plugin packages/modules.
- `PluginLocation.from_module("mod.name")` — an importable Python module/package.

Discovery reads INI metadata (`plugin.ini`, `<name>.ini`, or
`<name>-<version>.ini`) or, when no INI exists, falls back to a default entry
point derived from the module/package name.

A plugin entry can be:

- a single module (`greet.py` with `plugin(api)`), or
- a package (`greet/__init__.py` with `plugin(api)`), or
- described explicitly by an INI with an `entry_point = module:callable`.

### Multiple versions, one loaded

Several versions of the same plugin may be available. Only one version of a given
plugin name can be loaded at a time:

- `manager.load("x")` loads the **highest** version.
- `manager.load("x", "1.2.0")` loads that specific version (raises if absent).
- `manager.load_all()` loads the highest version of each plugin name.
- Loading a different version while one is loaded raises `PluginConflictError`;
  unload first.

See [Versioning](versioning.md) for comparison rules.

## Plugin metadata (`PluginInfo`)

Discovery returns `PluginInfo` records with:

- `name`, `version`, `description`, `author`
- `entry_point` (`module:callable`)
- `dependencies` (`list[PluginDependency]`)
- `conflicts` (list of plugin names)
- `capabilities` (list of tags, e.g. `network`, `disk`)
- `ini_path`, `source` (where it was found)
- `enabled_by_default` (whether `load_all` picks it up)

`PluginDependency` has `name`, `version` (a constraint like `>=1.2`), `kind`
(`"plugin"` or `"pip"`), and `optional`.

## The plugin API (`PluginAPI`)

While a plugin loads, the manager calls its entry point with a `PluginAPI`
(instance passed as `api`). Plugins use it to:

- register functions: `@api.function("name")` / `api.register_function(...)`
- register hooks: `@api.hook("name")` / `api.add_hook(...)`
- publish/subscribe: `api.publish(...)` / `api.subscribe(...)`
- call other plugins: `api.call(plugin, function, *args, **kwargs)`
- inspect the ecosystem: `api.get_info`, `api.get_loaded_info`, `api.is_loaded`,
  `api.loaded_plugins`, `api.available_plugins`, `api.get_capabilities`,
  `api.has_capability`, `api.plugins_with_capability`
- run hooks: `api.run_hook(name, ...)` (this plugin's hooks)

The plugin module may also define `unload(api)` for cleanup.

## Events (pub/sub)

`manager.bus` (an `EventBus`) is a synchronous, thread-safe pub/sub channel:

- `bus.subscribe(event, handler)` / `bus.subscribe_all(handler)`; handlers get
  `(event, *args, **kwargs)`.
- `bus.publish(event, *args, **kwargs)` runs handlers inline (blocking, in the
  caller's thread) and returns a list of non-`None` results.
- Async handlers are supported (run per-event). Handler exceptions are logged and
  skipped so they don't abort the event.
- Events are **exact-name** matching (no parent/child or wildcards).

See [Events](events.md).

## Hooks

Hooks are named, explicit extension points. A plugin registers one or more
implementations with `@api.hook("name")`. The host runs them with
`manager.run_hook(name, ...)` (all loaded plugins) or `api.run_hook(name, ...)`
(one plugin). Implementations run in registration order; non-`None` return values
are collected. Exceptions are logged and skipped. Hooks are not automatically
invoked — someone must call `run_hook`.

## Functions

Functions are plain callables a plugin exposes. The host calls them via
`manager.call(plugin, function, *args, **kwargs)`. A plugin can call another
plugin's functions through `api.call(...)` (positional/keyword args forwarded,
return value passed back). Only loaded plugins can be called.

## Dependencies, conflicts, capabilities

- **Dependencies**: declared in the INI `dependencies` (plugin deps, optionally
  version-constrained) and `pip_dependencies`/`requirements` (pip packages).
  A `pip:` prefix in `dependencies` is also recognized as a pip dependency. The
  manager loads plugin dependencies automatically before the dependent plugin.
  **Python/pip dependencies are not installed automatically.** If a plugin
  declares a pip dependency that is not available/installed, loading raises
  `PluginResolutionError` (install it manually). Missing or version-unsatisfied
  plugin dependencies raise `PluginResolutionError` (or skip the plugin in
  `load_all`).
  Dependency cycles are detected and reported as `PluginResolutionError`.
  When resolving, a dependency version is chosen that satisfies the constraint
  and does not conflict with already-loaded plugins.
- **Conflicts**: the INI `conflicts` list names plugins that cannot be loaded
  alongside this one; loading a conflicting plugin raises `PluginConflictError`.
  This is checked against already-loaded plugins and, when resolving
  dependencies, a dependency version that would conflict is avoided.
- **Loading is transactional for `load()`**: if loading a plugin or any of its
  dependencies fails, the plugins loaded during that call are rolled back (unloaded,
  unsubscribing from events), so a failed `load()` leaves no partial state.
  (`load_all()` keeps its skip-and-continue behavior for batches.)
- **Reloading**: unloading/loading in-process does not clear Python's module cache,
  so changing plugin code or loading a different version may require an application
  restart (see note in the README).
- **Capabilities**: advisory tags (e.g. `network`, `disk`) declared via the INI
  `capabilities` key. Inspect with `api.get_capabilities`,
  `api.has_capability`, `api.plugins_with_capability` (or manager equivalents).
  plugbus does not enforce them; use them to make load/allow decisions.

## Loading model

- **Unloading unsubscribes the plugin's event handlers.** The manager tracks the
  subscriptions a plugin registers via `api.subscribe(...)` and removes them when
  the plugin is unloaded (even if the plugin has no `unload()`). Its own
  `unload(api)` still runs first if present. Hooks/functions are cleared too, and
  the API is closed. (Previously handlers could linger on the bus after unload;
  they are now removed automatically.)
- `load_all()` skips plugins whose dependencies/conflicts can't be satisfied
  (logged) and continues with the rest, rather than aborting the whole batch.
- `LoadedPlugin` bundles the `PluginInfo`, the imported module, its `PluginAPI`,
  and an optional `unload` callable. Access via `manager.loaded[name]`.

## Resources (bundled data files)

Plugins can ship non-Python files (images, templates, etc.) inside their package
and read them with `plugbus.resources` (backed by `importlib.resources`), which
works from normal installs, zips, and PyInstaller-frozen apps. See
[API reference — Resources](api.md#resources-plugbusresources) for
`resources`/`read_resource`/`resource_path` and the `api.resource`/`api.read_resource`
shorthands. Prefer the file-like API over filesystem paths for frozen/zip
deployments.

Note: plugbus imports plugin modules dynamically, so PyInstaller cannot discover
them statically — bundle plugin code (hidden imports) and their data files
(e.g. `--add-data`/hooks) explicitly, or ship plugins as external data.