"""Single-module plugin: a plain Python module with a ``plugin(api)`` entry point."""

calls = []


def plugin(api):
    calls.append("loaded")

    @api.function("greet")
    def greet(name: str) -> str:
        # Demonstrates calling another plugin's function (dependency: clock)
        timestamp = api.call("clock", "now")
        return f"Hello, {name}! (at {timestamp})"

    @api.hook("before_greet")
    def _log_before_greet(name: str, **kwargs):
        api.publish("greet.before", name=name)


def unload(api):
    calls.append("unloaded")