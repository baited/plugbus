# Changelog

All notable changes to this project are documented here.

Format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- `PluginManager` ignored the callable part of a plugin's `entry_point` and
  always invoked the module's `plugin` (or `setup`) function. A custom entry
  point such as `entry_point = pkg:setup` or a submodule (`pkg:sub`) now
  resolves and invokes the declared callable. Submodule entry points also
  import correctly when the package isn't imported yet.
- Submodule entry points were still incomplete: `pkg:sub` failed when the
  submodule was already imported, and `pkg:sub:plugin` did not resolve. Entry
  points are now parsed by module/callable segments and submodules are
  resolved (and imported on demand) from the base package regardless of
  import state.
- `PluginManager.run_hook` in parallel modes (`THREAD`/`ASYNC`) invoked every
  plugin's hook twice: it ran each plugin's hooks and then re-ran the flattened
  hooks. It now collects hooks with `get_hooks` and runs each exactly once.
- `EventBus.publish(..., parallel=THREAD, block=False)` (fire-and-forget) ran
  handlers sequentially in a single worker. It now dispatches each handler to
  the thread pool concurrently, so handlers actually overlap.

## [0.2.1] - 2026-12-29

### Added
- Opt-in parallel and asynchronous execution:
  - `ExecutionMode` enum (`SYNC` / `THREAD` / `ASYNC`) in `plugbus.typings`
    (re-exported from `plugbus`).
  - `EventBus.publish(..., parallel=..., block=...)`: keyword-only `parallel`
    and `block`. `THREAD`/`ASYNC` run handlers concurrently (completion order;
    order not guaranteed); `block=False` returns a future/handle for
    fire-and-forget. `SYNC` default behavior (sequential, ordered, results
    list) is unchanged.
  - `PluginAPI.run_hook` / `PluginManager.run_hook(..., parallel=...)` accept
    the same `parallel` option. Hooks are value-returning and always run to
    completion (no fire-and-forget); parallel modes exclude `None` results.
  - Async execution uses a dedicated background loop and supports both sync
    and async caller contexts.
- Internal shared helper `run_callables_in_parallel` / `_safe_call`
- Central plugin-manager accessors `get_manager` / `set_manager` /
  `get_or_create_manager` (mirror the bus accessors; `get_manager` does not
  create). `set_bus`/`set_manager` now return the object they set, so
  `bus = set_bus(EventBus())` / `mgr = set_manager(PluginManager(...))` work.
- Added `examples/test_demo.py` (headless tests for the GUI demo) and
  `[tool.pytest.ini_options]`. GUI tests skip automatically when no display is
  available; CI (`.github/workflows/tests.yml`) runs them under `xvfb` and also
  verifies the no-display skip path.

### Fixed
- Demo: the Tools "Run plugin function" panel now lists all discovered plugins
  (annotated `[loaded]`/`[available]`) instead of only loaded ones, and
  auto-loads a plugin when selected/run. Fixed `load_plugin` to use
  `LoadedPlugin.info` and made plugin-log writes tolerant when the dialog is
  closed; added tests for these.

### Notes
- Parallel modes intentionally do not guarantee order and do not protect
  against shared-state races in plugins. Fire-and-forget errors are logged;
  the returned handle can be used to surface them.

## [Unreleased]

No pending changes.

## [0.2.0] - 2026-12-29

Bug-fix release (tag `v0.2.0`, commit `4c1d450`).

### Fixed
- `~=` constraints now implement PEP 440 compatible-release semantics with a
  real upper bound (`~=X.Y.Z` → `>=X.Y.Z, ==X.Y.*`; `~=X.Y` → `>=X.Y, ==X.*`),
  verified against `packaging`.
- Circular plugin dependencies are detected and raise `PluginResolutionError`.
- `load()` is transactional: on failure, plugins loaded during that call are
  rolled back (unloaded and unsubscribed from events), leaving no partial
  state.
- Dependency resolution prefers an already-loaded compatible version and avoids
  selecting versions that would conflict with loaded plugins.
- A `pip:` prefix in `dependencies` is parsed as a pip dependency (not a plugin
  named `pip:...`).
- Python packages are **not** auto-installed; if a required pip dependency is
  not available/installed, loading raises `PluginResolutionError`.

### Changed
- Version bumped to 0.2.0 (`pyproject.toml`, `plugbus.__version__`).

### Notes
- Unloading a plugin unsubscribes its event handlers (added in this cycle
  prior to the 0.2.0 tag; see `e41a852`).
- Reloading in-process still requires an application restart (Python module
  cache is not cleared).

## [0.1.0] - 2026-12-28

Initial plugin-system release (tag `v0.1.0`, commit `5cd95b9`).

### Added
- Plugin discovery from multiple locations (directories and importable modules/
  packages), with `plugin.ini` / `<name>.ini` / `<name>-<version>.ini` metadata.
- Versioning (numeric, pre/post/dev, `~=` handling) and `Version`,
  `compare_versions`, `latest`; multiple versions available, one loaded at a
  time; `load_all` selects the highest version per plugin.
- Pub/sub `EventBus` (sync and async handlers, global subscribers, central
  bus accessors `get_bus`/`set_bus`/`get_or_create_bus`).
- Hooks (registered via `api.hook`, invocable via `run_hook` with return
  values) and functions (`api.function`/`api.call`), including cross-plugin
  `api.call`.
- Dependency and conflict resolution (plugin deps with constraints; pip deps
  declared but not auto-installed), and capabilities (advisory tags).
- Runtime `load`/`unload`/`load_all` with transactional single loads and
  unload unsubscribing handlers.
- Plugin metadata via INI; single-module and package plugins; bundled resource
  access via `plugbus.resources` (with `encoding`, default UTF-8, and a
  `PLATFORM_DEFAULT` sentinel).
- `plugbus.typings` with runtime-checkable `Protocol` definitions for public
  classes.
- Example plugins/demo, `tools/new_plugin.py` scaffolder, and
  `tools/scan_capabilities.py` AST-based capability scanner.
- Apache-2.0 license; packaging via hatchling (library in the wheel, examples/
  tools/docs in the sdist); `docs/` usage and API reference.

[Unreleased]: https://github.com/baited/plugbus/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/baited/plugbus/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/baited/plugbus/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/baited/plugbus/releases/tag/v0.1.0