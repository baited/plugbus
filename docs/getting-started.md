# Getting started

## Install

Install from the Git repository:

```powershell
pip install "git+https://github.com/baited/plugbus.git"
# pin a tag or commit
pip install "git+https://github.com/baited/plugbus.git@v0.1.0"
```

With uv:

```powershell
uv add "git+https://github.com/baited/plugbus.git"
```

(PyPI availability is not yet decided; no PyPI install instructions are provided.)

Requires Python 3.12+. There are no runtime dependencies.

## Your first plugin

A plugin is described by an INI file and a Python entry point. Plugins can be a
single module or a package.

Layout:

```
my_project/
  plugins/
    greet/
      plugin.ini
      __init__.py
```

`plugins/greet/plugin.ini`:

```ini
[plugin]
name = greet
version = 1.0.0
description = Greets users
entry_point = greet:plugin
```

`plugins/greet/__init__.py`:

```python
def plugin(api):
    @api.function("greet")
    def greet(name: str) -> str:
        return f"Hello, {name}!"
```

`entry_point` is `module:callable`. For a package, `greet:plugin` imports the
`greet` package and calls its `plugin` function. For a single module, use
`greet_module:plugin` (or place `greet_module.py` next to the INI and let the
finder/loader import it).

## Load and use

```python
from plugbus import PluginManager, PluginFinder

manager = PluginManager(PluginFinder(["plugins"]))
manager.load_all()            # or manager.load("greet")

print(manager.call("greet", "greet", "world"))  # Hello, world!

manager.unload("greet")
```

- `PluginFinder(...)` takes one or more locations (directories or importable
  module/package names).
- `manager.load_all()` loads all enabled plugins (resolving dependencies and
  honoring conflicts); `manager.load(name, version=None)` loads one (highest
  version by default).
- `manager.call(plugin, function, *args, **kwargs)` calls a function a plugin
  registered.

## Loading from multiple locations

```python
from plugbus import PluginManager, PluginFinder, PluginLocation

finder = PluginFinder([
    PluginLocation.from_path("plugins_a"),
    PluginLocation.from_path("plugins_b"),
    PluginLocation.from_module("some_installed_plugins"),
])
manager = PluginManager(finder)
```

Later locations override earlier ones for identical `(name, version)` entries.

## Unloading / reloading

```python
manager.unload("greet")                 # unload by name (loaded version)
manager.unload("greet", version="1.0.0") # unload a specific version
manager.unload_all()

# Loading a different version of an already-loaded name raises PluginConflictError;
# unload first, then load the other version.
```

## Async and events (quick example)

```python
manager.bus.publish("user.login", user="gary")

def on_login(event, user):
    print("logged in", user)

sub = manager.bus.subscribe("user.login", on_login)
manager.bus.publish("user.login", user="sara")
sub()  # unsubscribe
```

See [Events](events.md) for semantics (blocking, exceptions, async handlers).

## Next steps

- Writing plugins: [Plugin author guide](plugin-authoring.md)
- API details: [API reference](api.md)
- Version selection: [Versioning](versioning.md)