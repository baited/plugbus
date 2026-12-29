"""plugbus: a lightweight, runtime plugin system for Python.

Quick start::

    from plugbus import PluginManager, PluginFinder, PluginLocation

    finder = PluginFinder(["./plugins"])
    manager = PluginManager(finder)
    manager.load_all()

    manager.bus.publish("user.login", user="gary")

See the README for the plugin ``plugin.ini`` format and API.
"""

from . import typings
from .events import Event, EventBus, get_bus, get_or_create_bus, set_bus
from .finder import PluginFinder, PluginLocation
from .manager import (
    PluginConflictError,
    PluginError,
    PluginLoadError,
    PluginManager,
    PluginNotFoundError,
    PluginResolutionError,
    get_manager,
    get_or_create_manager,
    set_manager,
)
from .plugin import PluginAPI, PluginDependency, PluginInfo
from .resources import (
    PLATFORM_DEFAULT,
    ResourceNotFoundError,
    read_resource,
    resource_path,
    resources,
)
from .typings import (
    ExecutionMode,
    EventBusLike,
    LoadedPluginLike,
    PluginAPILike,
    PluginDependencyLike,
    PluginFinderLike,
    PluginInfoLike,
    PluginLocationLike,
    PluginManagerLike,
    VersionLike,
)
from .versioning import Version, compare_versions, latest

__all__ = [
    "Event",
    "EventBus",
    "get_bus",
    "get_or_create_bus",
    "set_bus",
    "PluginAPI",
    "PluginConflictError",
    "PluginDependency",
    "PluginError",
    "PluginFinder",
    "PluginInfo",
    "PluginLoadError",
    "PluginLocation",
    "PluginManager",
    "PluginNotFoundError",
    "PluginResolutionError",
    "get_manager",
    "get_or_create_manager",
    "set_manager",
    "Version",
    "ResourceNotFoundError",
    "PLATFORM_DEFAULT",
    "resources",
    "read_resource",
    "resource_path",
    "compare_versions",
    "latest",
    "typings",
    "ExecutionMode",
    "EventBusLike",
    "LoadedPluginLike",
    "PluginAPILike",
    "PluginDependencyLike",
    "PluginFinderLike",
    "PluginInfoLike",
    "PluginLocationLike",
    "PluginManagerLike",
    "VersionLike",
]

__version__ = "0.2.1"