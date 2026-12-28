# Plugin author guide

This page explains how to write a plugbus plugin: the two supported shapes (single
module or package), the INI metadata, the `plugin(api)` contract, and the API you
can use. It ends with best practices and examples.

## Shapes

### 1. Python package

```
plugins/greet/
  plugin.ini
  __init__.py
```

`plugin.ini`:

```ini
[plugin]
name = greet
version = 1.2.0
description = Greets users
author = Your Name
entry_point = greet:plugin
```

`__init__.py`:

```python
def plugin(api):
    @api.function("greet")
    def greet(name: str) -> str:
        return f"Hello, {name}!"
```

The `entry_point` is `package.module:callable`. For the package itself,
`greet:plugin` imports the `greet` package and calls its `plugin` attribute.

### 2. Single module

```
plugins/
  greeter.py
  greeter.ini
```

`greeter.ini`:

```ini
[plugin]
name = greeter
version = 1.0.0
entry_point = greeter:plugin
```

`greeter.py`:

```python
def plugin(api):
    @api.function("shout")
    def shout(text: str) -> str:
        return text.upper()
```

If the INI is named `<module>.ini` and sits next to `<module>.py`, the loader can
also resolve the module automatically; an explicit `entry_point` is recommended.

If no INI exists next to a `.py`/package, the finder treats it as a plugin with a
default `0.0.0` version and default entry point — but you should provide an INI so
version, dependencies, and capabilities are explicit.

## The INI format

INI files have a single `[plugin]` section. Recognized keys:

| Key | Required | Description |
| --- | --- | --- |
| `name` | no (defaults to filename stem) | Plugin name (unique identity). |
| `version` | no (defaults `0.0.0`) | Version string (see versioning). |
| `description` | no | Human-readable description. |
| `author` | no | Author string. |
| `entry_point` | no (`<name>:plugin`) | `module:callable` to invoke on load. |
| `dependencies` | no | Plugin deps, comma/newline separated, optional constraints (`name>=1.2`). |
| `pip_dependencies` / `requirements` | no | Pip package requirements (recorded, not auto-installed). |
| `conflicts` | no | Comma/newline separated plugin names that can't coexist. |
| `capabilities` | no | Comma/newline separated capability tags (`network`, `disk`, ...). |
| `enabled` | no (`true`) | Whether `load_all` loads it by default. |

Dependency constraint operators: `>=`, `<=`, `==`, `!=`, `>`, `<`, `~=`.

Example with everything:

```ini
[plugin]
name = netclient
version = 0.3.1
description = HTTP client plugin
author = Jane Doe
entry_point = netclient:plugin
dependencies = clock>=0.1.0, requests>=2
pip_dependencies = aiohttp>=3.8
conflicts = legacy_client
capabilities = network, disk
enabled = true
```

## The `plugin(api)` contract

On load, the manager imports the entry point and calls it with a `PluginAPI`:

```python
def plugin(api):
    # register functions, hooks, subscriptions; the api is the plugin's handle
    ...

def unload(api):
    # optional cleanup; called on unload
    ...
```

- The callable may be named `plugin` (conventional) or `setup` (fallback).
- `unload(api)` is optional; if absent, the API is still closed and cleaned up.

### API used inside a plugin

Register a function:

```python
@api.function("add")
def add(a: int, b: int) -> int:
    return a + b

# or:
def multiply(a, b):
    return a * b
api.register_function("multiply", multiply)
```

`api.function()` with no name uses the function's `__name__`.

Register a hook:

```python
@api.hook("before_save")
def validate(obj, **kwargs):
    if not obj.get("id"):
        return "missing id"   # returned value surfaces to run_hook caller
```

Publish/subscribe:

```python
api.publish("saved", id=obj["id"])

def on_saved(event, id):
    print("saved", id)
api.subscribe("saved", on_saved)
```

Call another plugin (must be loaded; dependencies are auto-loaded):

```python
@api.function("compute")
def compute(x, y, factor):
    return api.call("clock", "now")  # returns the target's return value
```

Inspect the ecosystem:

```python
api.get_info("clock")            # PluginInfo | None (discovered, loaded or not)
api.get_loaded_info("clock")     # PluginInfo | None (if loaded)
api.is_loaded("clock")
api.loaded_plugins()
api.available_plugins()
api.get_capabilities("clock")
api.has_capability("clock", "network")
api.plugins_with_capability("network")
```

Run hooks within this plugin:

```python
api.run_hook("before_save", obj)
```

### `PluginAPI` methods (summary)

- `function(name=None)` — decorator to register a function.
- `register_function(name, func)` — register explicitly.
- `get_function(name)` — retrieve a registered function (raises `KeyError` if absent).
- `function_names()` — sorted registered function names.
- `hook(name)` — decorator to register a hook implementation.
- `add_hook(name, func)` — register a hook explicitly.
- `get_hooks(name)` — list implementations for a hook.
- `hook_names()` — sorted hook names.
- `run_hook(name, *args, **kwargs)` — run this plugin's implementations; returns
  list of non-`None` results.
- `subscribe(event, handler)` — subscribe to the bus (returns an unsubscribe callable).
- `publish(event, *args, **kwargs)` — publish to the bus.
- `call(plugin, function, *args, **kwargs)` — call another plugin's function.
- `get_info` / `get_loaded_info` / `is_loaded` / `loaded_plugins` /
  `available_plugins` / `get_capabilities` / `has_capability` /
  `plugins_with_capability` — ecosystem inspection.
- `plugin_name`, `plugin_version` — identity.
- `close()` — called on unload; clears hooks/functions and marks the API closed.

## Best practices

- Declare `version`, `dependencies`, `conflicts`, and `capabilities` explicitly in
  the INI; don't rely on auto-discovery.
- One plugin name = one loaded version; coordinate upgrades via unload/load.
- Make `unload(api)` idempotent and clean up resources/subscriptions you own.
- Keep functions/hooks synchronous unless you need async; note that
  `api.call`/hooks are synchronous.
- Capabilities are advisory — document what they mean for your plugin.
- Avoid side effects at import time; do work inside `plugin(api)` so failures are
  caught and reported at load time.
- Guard global state so a plugin can be unloaded/reloaded cleanly.

## Example: a plugin with a hook and a dependency

`plugins/loud/ plugin.ini`:

```ini
[plugin]
name = loud
version = 1.0.0
entry_point = loud:plugin
dependencies = clock>=0.1.0
```

`plugins/loud/__init__.py`:

```python
def plugin(api):
    @api.function("shout_with_time")
    def shout_with_time(msg: str) -> str:
        now = api.call("clock", "now")
        return f"{msg}! ({now})".upper()

    @api.hook("before_greet")
    def _log(name, **kwargs):
        api.publish("loud.before_greet", name=name)
```

`load_all()` will load `clock` first (dependency), then `loud`.