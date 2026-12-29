"""Word-count plugin package (demonstrates bundled resources + hooks)."""

from __future__ import annotations

# A bundled resource file shipped inside this package (readme.txt).
RESOURCE_NAME = "readme.txt"


def plugin(api):
    @api.function("wordcount")
    def wordcount(text: str) -> int:
        return len(text.split())

    @api.function("resources_demo")
    def resources_demo() -> str:
        # Read a bundled resource from this plugin's package.
        return api.read_resource("readme.txt").strip()

    @api.hook("text.preprocess")
    def _uppercase(text: str, **kwargs):
        # Hook with a return value (transform) demonstrates hook return values.
        return text.upper()

    @api.function("greet_time")
    def greet_time(name: str) -> str:
        # Depends on clock (declared in plugin.ini).
        ts = api.call("clock", "now")
        return f"Hello, {name}! ({ts})"


def unload(api):
    pass