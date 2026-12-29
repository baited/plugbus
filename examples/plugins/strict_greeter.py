"""Single-module plugin that conflicts with ``greet`` (demonstrates conflicts)."""


def plugin(api):
    @api.function("greet_strict")
    def greet_strict(name: str) -> str:
        return f"GOOD MORNING, {name.upper()}!"

    @api.hook("before_greet")
    def _log(name: str, **kwargs):
        api.publish("strict_greeter.before", name=name)