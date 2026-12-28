# Events (pub/sub)

plugbus provides a small, synchronous, thread-safe event bus.

## Basics

```python
from plugbus import EventBus

bus = EventBus()

def on_greet(event, name):
    print("greeted", name)

unsubscribe = bus.subscribe("greet", on_greet)
results = bus.publish("greet", "gary")   # runs on_greet inline
unsubscribe()
```

- `subscribe(event, handler)` registers a handler for an exact event name.
  Returns an `unsubscribe()` callable.
- `subscribe_all(handler)` registers a handler for every event (it receives the
  event name as the first argument, then the published args).
- `publish(event, *args, **kwargs)` invokes handlers and returns a list of
  non-`None` results (globals first, then event-specific handlers, in
  subscription order).
- `unsubscribe(event, handler)` removes a handler explicitly.
- `subscriber_count(event=None)` reports subscriber counts (`None` = total).
- `clear()` removes all subscribers.

Handlers are called as `handler(event, *args, **kwargs)`.

## Threading and blocking

- Publishing is **synchronous and blocking**: `publish` runs handlers inline in
  the caller's thread and returns when all handlers finish. It does not spawn a
  thread.
- The bus is thread-safe for subscribe/publish (handlers are copied under a lock
  at publish time), but handlers themselves run on whoever calls `publish`.

## Handler exceptions

- A handler raising `Exception` is caught, logged, and treated as returning
  `None`; publishing continues with the remaining handlers. The exception does
  not propagate and does not abort the event.
- `BaseException` subclasses (e.g. `KeyboardInterrupt`, `SystemExit`) are **not**
  caught and will propagate.

Async handlers (`async def`) are supported and awaited per-event; the event loop
used is a fresh one per coroutine handler (via `asyncio.run`), so avoid publishing
from within a running asyncio loop. Async handler exceptions are logged and
treated as `None`.

## Central bus (optional)

If you want one shared bus available to all code (independent of any
`PluginManager`), use the module-level accessors in `plugbus.events` (also exported
from `plugbus`):

```python
from plugbus import get_bus, set_bus, get_or_create_bus, EventBus

bus = get_bus()          # None if no bus has been set (does NOT create one)
set_bus(my_bus)          # install a bus as the default
set_bus(None)            # clear the default

get_or_create_bus()      # return the default, creating+setting one if absent
```

- `get_bus()` returns the current default or `None`; it never creates a bus.
- `set_bus(bus)` (or `None` to clear) installs/removes the default.
- `get_or_create_bus()` returns the default, creating and setting an `EventBus` if
  none exists.

You can then pass that bus to a manager to share it: `PluginManager(finder, bus=bus)`,
or just use the bus directly without any manager.

## Plugins and events

Plugins get the bus via the manager (`manager.bus`) or the plugin API
(`api.subscribe`, `api.publish`). The manager also publishes lifecycle events:

- `plugin_loaded` — `plugin`, `version`, `api`
- `plugin_unloaded` — `plugin`, `version`
- `plugin_error` — `plugin`, `error` (on load failure)

When a plugin is unloaded, the handlers it registered via `api.subscribe(...)`
are automatically removed from the bus (the manager tracks them and unsubscribes
on unload, even if the plugin has no `unload()` hook). The plugin's own
`unload(api)` runs first if defined.

Example:

```python
events = []
manager.bus.subscribe("plugin_loaded", lambda event, plugin, version, api: events.append(plugin))
manager.load("greeter")
assert "greeter" in events
```

## Event name matching

Matching is **exact and literal**. Event names are strings; `.` has no special
meaning and there is no parent/child propagation or wildcard matching. To react to
several events, subscribe to each explicitly (or use `subscribe_all`).

## Low-level `Event` value object

```python
from plugbus import Event
e = Event("greet", {"name": "gary"})
```

`Event` is provided as a convenience value object, but the bus currently passes
the event name string plus positional/keyword arguments to handlers — not an
`Event` instance. If you need the `data` mapping, pass it as an argument instead.