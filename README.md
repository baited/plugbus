# plugbus

A lightweight, dependency-free plugin system for Python 3.12+ with runtime
loading/unloading, versioned plugins, an event pub/sub bus, hooks, and a
plugin-to-plugin function API.

> Full documentation (usage + complete API reference) lives in [`docs/`](docs/README.md).
> See [changes.md](changes.md) for the version history and an Unreleased section.

> Note: At the time of release, this code is 100% AI generated.

## Features

- **Plugin finder** — discovers plugins across multiple directories and importable
  Python modules/packages.
- **Versioning** — compare version strings (`1.10.0 > 1.9.0`, pre-releases, etc.). A
  plugin can have many versions available but only one can be loaded at a time.
- **Event system** — synchronous, thread-safe pub/sub (`EventBus`), including
  wildcard-style global subscribers and async handlers.
- **Hooks** — plugins register named hooks; the host invokes them via `PluginAPI`.
- **Functions** — plugins register named functions that other plugins/the host call.
- **Dependencies** — plugins declare plugin and pip dependencies; the manager loads
  them automatically and validates version constraints.
- **Conflicts** — plugins declare conflicting plugins; loading a conflicting plugin
  raises `PluginConflictError`.
- **Runtime load/unload** — `manager.load` / `manager.unload` at any time.
- **INI metadata** — each plugin is described by an `plugin.ini` / `<name>.ini`.
- **Module or package** — a plugin can be a single `.py` module or a Python package.

## Install

```powershell
uv sync
```

## Quick start

Layout:

```
my_project/
  plugins/
    greet/
      plugin.ini
      __init__.py
    clock/
      plugin.ini
      __init__.py
```

`plugins/greet/plugin.ini`:

```ini
[plugin]
name = greet
version = 1.2.0
description = Greets users
entry_point = greet:plugin
dependencies = clock>=0.1.0
conflicts = strict_greeter
```

`plugins/greet/__init__.py`:

```python
def plugin(api):
    @api.function("greet")
    def greet(name: str) -> str:
        return f"Hello, {name}!"

    @api.hook("before_greet")
    def _log(name, **kwargs):
        api.publish("greet.before", name=name)
```

Host:

```python
from plugbus import PluginManager, PluginFinder

manager = PluginManager(PluginFinder(["plugins"]))
manager.load_all()                 # or manager.load("greet")

print(manager.call("greet", "greet", "world"))   # Hello, world!

manager.bus.publish("app.start")
manager.unload("greet")
```

## Plugin API

Inside `plugin(api)`:

| Call | Purpose |
| --- | --- |
| `api.function("name")` / `api.register_function("name", fn)` | expose a callable |
| `api.hook("name")` (decorator) or `api.add_hook("name", fn)` | register a hook |
| `api.call(plugin, function, *args, **kw)` | call another plugin's function, forwarding args and returning its value |
| `api.get_info(plugin)` | metadata (`PluginInfo`) for a discovered plugin, or `None` (loaded or not) |
| `api.get_loaded_info(plugin)` | metadata for a loaded plugin, or `None` |
| `api.is_loaded(plugin)` | whether a plugin with that name is loaded |
| `api.loaded_plugins()` | sorted names of loaded plugins |
| `api.available_plugins()` | metadata for every discovered plugin |
| `api.get_capabilities(plugin)` | capability tags a plugin declares (`[]` if none/unknown) |
| `api.has_capability(plugin, cap)` | whether a plugin declares `cap` |
| `api.plugins_with_capability(cap)` | names of all discovered plugins declaring `cap` |
| `api.run_hook("name", *args, **kw)` | run this plugin's hooks, return results |
| `api.subscribe(event, fn)` / `api.publish(event, *a, **kw)` | use the bus |
| `api.plugin_name`, `api.plugin_version` | identity |

### Capabilities

Plugins can declare capability tags in their INI (`capabilities = network, disk`).
These describe what a plugin can do (e.g. disk, network, db access) so hosts and
other plugins can inspect and reason about capabilities without loading or calling
them. Discovery is metadata-only:

```python
api.get_capabilities("net")        # ["network", "disk"]
api.has_capability("net", "disk")  # True
api.plugins_with_capability("network")  # ["net", ...]
```

Host-side equivalents: `manager.get_capabilities(name)` and
`manager.plugins_with_capability(cap)`. Capabilities are advisory tags — plugbus
does not enforce them; use them to decide what to load/allow.

### Calling other plugins

A plugin can call a function registered by another plugin via `api.call`. It
forwards positional and keyword arguments unchanged and returns the target's
return value. The target must be loaded (dependencies are loaded automatically):

```python
# lib plugin exposes api.function("add", ...)
def plugin(api):
    @api.function("add")
    def add(a, b, scale=1):
        return (a + b) * scale

# dependent plugin
def plugin(api):
    @api.function("compute")
    def compute(x, y, factor):
        return api.call("lib", "add", x, y, scale=factor)  # -> (x+y)*factor
```

Raises `PluginNotFoundError` if the target plugin/function isn't available.

The module may also define `unload(api)` for cleanup.

### Hooks

Hooks are named extension points. A plugin registers one or more implementations
with `@api.hook("name")`. The host runs them with `manager.run_hook("name", ...)`,
which invokes every implementation across all loaded plugins (in registration
order) and returns the list of non-`None` return values. Returning `None` means
"no contribution"; exceptions in a hook are logged and skipped so one bad hook
cannot break the caller. You can also run a single plugin's hooks via
`manager.get_api("name").run_hook(...)`.

```python
# plugin
@api.hook("before_save")
def validate(obj, **kwargs):
    if not obj.get("id"):
        return "missing id"   # surfaced to the caller

# host
results = manager.run_hook("before_save", {"name": "x"})
if results:
    ...  # inspect rejections
```

## INI reference

```ini
[plugin]
name = myplugin          ; required (defaults to filename stem)
version = 1.0.0          ; required (defaults to 0.0.0)
description = ...
author = ...
entry_point = pkg.module:plugin   ; module:callable (defaults to <name>:plugin)
dependencies = lib>=1.0, other    ; comma/newline separated; prefix pip: or use pip_dependencies
conflicts = a, b
capabilities = network, disk   ; optional tags for capability discovery
enabled = true           ; whether load_all() picks it up
```

Dependencies support constraints: `name>=1.2`, `==2.0`, `!=1.3`, etc. Entries in
`pip_dependencies` (or `requirements`) are recorded as pip dependencies (not
auto-installed).

## Version strings

Versions are compared numerically per component, so `1.10.0 > 1.9.0` (not
lexicographic). Pre-releases (`1.0.0-alpha`, `1.0.0rc1`), post-releases
(`1.0.0.post1`) and dev releases are supported; unparseable strings sort last.

```python
from plugbus import Version, compare_versions, latest

compare_versions("1.10.0", "1.9.0")   # 1
Version("1.0.0-rc1") < Version("1.0.0")
latest(["1.0.0", "1.10.0"])           # Version("1.10.0")
```

## Errors

- `PluginNotFoundError` — plugin/version not found or not loaded.
- `PluginLoadError` — plugin failed to import/register.
- `PluginConflictError` — version or conflict violation.
- `PluginResolutionError` — missing/unsatisfied dependency.

Loading is transactional per plugin: a failed load leaves the previous state intact.

## Tests

```powershell
uv run pytest -q
```

Covers the core library (`tests/`) and the GUI demo (`examples/test_demo.py`).
The GUI tests drive `examples/demo.py` headlessly and **skip gracefully when no
display is available** (e.g. a plain headless CI runner). For real coverage of
the tkinter tests on Linux, run them under a virtual display, e.g.:

```powershell
# Ubuntu CI: install xvfb and run under it
xvfb-run -a uv run pytest -q
```

There is a GitHub Actions workflow (`.github/workflows/tests.yml`) that runs the
suite on Ubuntu with `xvfb` (so the GUI tests execute) and also runs the demo
tests with `DISPLAY` unset to verify they skip cleanly.

## Demo

Run the example GUI (tabbed text editor with plugin load/unload, a "Run plugin
function" panel — select an unloaded plugin to auto-load it, comma-separated
args with int/float coercion, shows result/error — and a recent-events view)
from the repository root:

```powershell
uv run python examples/demo.py
```

The example plugins live in `examples/plugins` and demonstrate functions, hooks,
events, dependencies, conflicts, bundled resources, and capabilities. The GUI's
behavior is covered by `examples/test_demo.py` (run with `uv run pytest`).

The demo is not shipped with the packaged library; it lives in `examples/`.

## Installing

Install from the Git repository:

```powershell
pip install "git+https://github.com/baited/plugbus.git"
# or pin a tag / commit
pip install "git+https://github.com/baited/plugbus.git@v0.1.0"
```

With uv: `uv add "git+https://github.com/baited/plugbus.git"`.

## License

MIT — see [LICENSE](LICENSE). You may use, modify, and redistribute the code
freely.