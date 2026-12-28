"""Example host app demonstrating the plugbus API."""

from __future__ import annotations

from pathlib import Path

from plugbus import PluginManager, PluginFinder


def main() -> None:
    plugin_dir = Path(__file__).resolve().parents[2] / "examples" / "plugins"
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