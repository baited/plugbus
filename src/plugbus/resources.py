"""Access to resources (data files) bundled with plugins.

Helpers let a plugin (or the host) read non-Python files (images, templates,
etc.) that ship inside a plugin's Python package/module, using
:mod:`importlib.resources` so the same code works from a normal install, a zipped
install, and PyInstaller-frozen apps (where the resource lives inside the bundle).

Resolve a plugin to an importable module/package with one of:

- a loaded plugin name (looks up the manager's loaded module),
- a ``PluginInfo`` (uses its entry point / name),
- a module name string (e.g. ``"greet"`` or ``"greet.sub"``),
- an already-imported module object.

Then read or locate files inside that package.

Notes:
- Prefer ``resources()``/``read_resource()`` over filesystem paths: they work when
  the package is inside a zip or a PyInstaller bundle (``sys._MEIPASS``).
- ``resource_path`` returns a real filesystem path only when the resource exists as
  a file on disk; otherwise it returns ``None`` (use the file-like object from
  ``resources()``/``read_resource()`` instead).
- ``PluginInfo.source`` (a folder of loose plugin files) is not a package and is
  not used here; resources must live inside an importable package/module.
"""

from __future__ import annotations

import importlib
import importlib.resources as ir
import os
from typing import Any, Final

from .manager import LoadedPlugin
from .plugin import PluginInfo


class ResourceNotFoundError(ImportError):
    """Raised when a plugin or its resource cannot be found."""


class _PlatformDefault:
    """Sentinel type for the platform default text encoding.

    Pass ``encoding=PLATFORM_DEFAULT`` to open text resources using the
    interpreter's default (typically ``locale.getpreferredencoding``), rather than
    UTF-8. It is not a valid encoding name itself.
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "PLATFORM_DEFAULT"

    def __bool__(self) -> bool:
        return False


PLATFORM_DEFAULT: Final = _PlatformDefault()


def _module_name_from_info(info: PluginInfo) -> str:
    if info.entry_point:
        return info.entry_point.split(":")[0]
    return info.name


def _resolve_module(
    plugin: str | PluginInfo | LoadedPlugin | Any,
    manager: Any | None = None,
) -> tuple[str, Any]:
    """Return (module_name, module) for a plugin/loaded plugin/module reference."""
    # LoadedPlugin (has .info/.module)
    if hasattr(plugin, "module") and hasattr(plugin, "info"):
        return plugin.info.name, plugin.module
    # PluginInfo (dataclass with .entry_point/.name)
    if isinstance(plugin, PluginInfo):
        module_name = _module_name_from_info(plugin)
        return module_name, importlib.import_module(module_name)
    # Manager loaded lookup by name
    if manager is not None and hasattr(manager, "loaded") and isinstance(plugin, str):
        loaded = manager.loaded.get(plugin)
        if loaded is not None:
            return loaded.info.name, loaded.module
    # Already a module object
    if hasattr(plugin, "__name__") and hasattr(plugin, "__spec__"):
        return plugin.__name__, plugin
    # Bare module name string
    if isinstance(plugin, str):
        module = importlib.import_module(plugin)
        return plugin, module
    raise ResourceNotFoundError(f"Cannot resolve plugin/module from {plugin!r}")


def _traversal(plugin, *parts, manager=None) -> tuple[str, ir.Traversable]:
    module_name, module = _resolve_module(plugin, manager)
    try:
        return module_name, ir.files(module).joinpath(*parts)
    except (ModuleNotFoundError, ValueError, TypeError, FileNotFoundError) as exc:
        raise ResourceNotFoundError(
            f"Resource {parts!r} not found in module {module_name!r}: {exc}"
        ) from exc


def resources(
    plugin,
    *parts: str,
    manager: Any | None = None,
    binary: bool = False,
    encoding: str | _PlatformDefault = "utf-8",
):
    """Open a resource inside a plugin's package and return a file-like object.

    ``binary=True`` opens in binary mode (``encoding`` is ignored). Otherwise the
    file is opened in text mode using ``encoding``:
      * default ``"utf-8"``,
      * pass ``encoding=PLATFORM_DEFAULT`` to use the platform/interpreter default
        (``locale.getpreferredencoding(False)``) instead.

    ``parts`` is the path inside the package (e.g. ``("data", "logo.png")``).

    Raises :class:`ResourceNotFoundError` if the plugin module or resource is
    missing. Use ``read_resource`` for a one-shot read.
    """
    _, traversal = _traversal(plugin, *parts, manager=manager)
    if binary:
        mode = "rb"
        kwargs: dict[str, Any] = {}
    else:
        mode = "r"
        if isinstance(encoding, _PlatformDefault):
            kwargs = {}  # let open() use the platform default
        else:
            kwargs = {"encoding": encoding}
    try:
        return traversal.open(mode, **kwargs)
    except (IsADirectoryError, FileNotFoundError, NotADirectoryError, ValueError, UnicodeError) as exc:
        raise ResourceNotFoundError(
            f"Could not open resource {parts!r}: {exc}"
        ) from exc


def read_resource(
    plugin,
    *parts: str,
    manager: Any | None = None,
    binary: bool = False,
    encoding: str | _PlatformDefault = "utf-8",
) -> str | bytes:
    """Read a resource and return its contents (``str`` for text, ``bytes`` for binary).

    See ``resources()`` for the ``binary``/``encoding`` semantics. By default text
    is decoded as UTF-8; pass ``encoding=PLATFORM_DEFAULT`` to use the platform
    default encoding instead.
    """
    with resources(plugin, *parts, manager=manager, binary=binary, encoding=encoding) as fh:
        return fh.read()


def resource_path(plugin, *parts: str, manager: Any | None = None) -> str | None:
    """Return a filesystem path to a resource if available, else ``None``.

    Works for plain filesystem installs. Returns ``None`` when the resource is not
    a real file on disk (e.g. inside a zip or PyInstaller bundle); prefer
    ``resources()``/``read_resource()`` in that case.
    """
    _, traversal = _traversal(plugin, *parts, manager=manager)
    # A real filesystem resource is usually a pathlib.Path (which is os.PathLike).
    try:
        path = os.fspath(traversal)
        if isinstance(path, (str, bytes)) and os.path.exists(path):
            return os.fsdecode(path) if isinstance(path, bytes) else path
    except (TypeError, OSError):
        pass
    inner = getattr(traversal, "path", None)
    if inner is not None:
        try:
            if os.path.exists(str(inner)):
                return str(inner)
        except OSError:
            pass
    return None


__all__ = [
    "ResourceNotFoundError",
    "PLATFORM_DEFAULT",
    "resources",
    "read_resource",
    "resource_path",
]