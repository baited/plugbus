"""Clock plugin package."""

from datetime import datetime, timezone


def plugin(api):
    @api.function("now")
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()


def unload(api):
    pass