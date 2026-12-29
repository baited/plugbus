"""Events demonstration plugin (subscribes to and publishes events)."""

from __future__ import annotations

MAX_EVENTS = 50


def plugin(api):
    recent: list[dict] = []

    def _record(event, *args, **kwargs):
        recent.append({"name": event, "args": args, "kwargs": kwargs})
        del recent[:-MAX_EVENTS]

    # Subscribe to several events the editor/plugins emit.
    api.subscribe("greet.before", _record)
    api.subscribe("demo.event", _record)
    api.subscribe("text.saved", _record)
    api.subscribe("plugin_loaded", _record)
    api.subscribe("plugin_unloaded", _record)

    @api.function("recent_events")
    def recent_events(limit: int = 10) -> list[dict]:
        return recent[-limit:]

    @api.function("publish_demo")
    def publish_demo(message: str) -> str:
        # Publish an event that the eventshow plugin itself and others may hear.
        api.publish("demo.event", message=message)
        return f"Published demo.event: {message}"


def unload(api):
    pass