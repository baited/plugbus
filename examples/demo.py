"""Example host app demonstrating the plugbus API.

Run from the repository root with::

    uv run python examples/demo.py

or, if ``plugbus`` is installed, ``python examples/demo.py``.
"""

from __future__ import annotations

from pathlib import Path

from plugbus import PluginManager, PluginFinder


def main() -> None:
    # examples/demo.py -> <repo>/examples/plugins
    plugin_dir = Path(__file__).resolve().parent / "plugins"
    manager = PluginManager(PluginFinder([plugin_dir]))
    manager.load_all()

    print("Loaded:", sorted(manager.loaded))
    print("Greet:", manager.call("greet", "greet", "world"))

    events = []
    manager.bus.subscribe("greet.before", lambda event, name: events.append(name))
    manager.call("greet", "greet", "again")
    print("Events:", events)

    manager.unload("greet")
    print("After unload greet:", "greet" not in manager.loaded)


if __name__ == "__main__":
    main()