"""Single-module plugin: a plain Python module with a ``plugin(api)`` entry point."""

calls = []


def plugin(api):
    calls.append("loaded")

    @api.function("greet")
    def greet(name: str) -> str:
        return f"Hello, {name}!"

    @api.hook("before_greet")
    def _log_before_greet(name: str, **kwargs):
        api.publish("greet.before", name=name)


def unload(api):
    calls.append("unloaded")