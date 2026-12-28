"""Single-module plugin (no package)."""

__version__ = "1.2.0"


def plugin(api):
    @api.function("greet")
    def greet(name: str) -> str:
        return f"Hello, {name}!"

    @api.hook("before_greet")
    def _log_before_greet(name: str, **kwargs):
        api.publish("greet.before", name=name)


def unload(api):
    api.publish("greet.unloaded")