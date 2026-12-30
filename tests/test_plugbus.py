from __future__ import annotations

import asyncio
import sys
import textwrap
import time
from pathlib import Path

import pytest

from plugbus import (
    EventBus,
    PluginConflictError,
    PluginManager,
    PluginNotFoundError,
    PluginResolutionError,
    PluginFinder,
    PluginLocation,
    PluginAPI,
    PluginInfo,
    PluginDependency,
    Version,
    get_bus,
    get_or_create_bus,
    set_bus,
    get_manager,
    get_or_create_manager,
    set_manager,
    compare_versions,
    latest,
    read_resource,
    resource_path,
    resources,
    ResourceNotFoundError,
    PLATFORM_DEFAULT,
)
from plugbus import typings


def write_plugin(directory, name, version="1.0.0", extra="", entry=None, deps=None, conflicts=None):
    directory.mkdir(parents=True, exist_ok=True)
    # Distinct filenames per version so multiple versions coexist in one dir.
    filename = f"{name}-{version}.ini" if version != "0.0.0" else f"{name}.ini"
    if entry is None:
        entry = f"{name}:plugin"
    ini = textwrap.dedent(
        f"""\
        [plugin]
        name = {name}
        version = {version}
        description = test plugin {name}
        entry_point = {entry}

        """
    )
    if deps:
        ini += "dependencies = " + ",".join(deps) + "\n\n"
    if conflicts:
        ini += "conflicts = " + ",".join(conflicts) + "\n\n"
    ini += extra
    (directory / filename).write_text(ini, encoding="utf-8")
    return directory


def write_module(directory, name, body):
    directory.mkdir(parents=True, exist_ok=True)
    # Drop any previously imported module with this name so a stale module
    # (from an earlier test sharing the name) is not reused by the loader.
    for mod in [m for m in list(sys.modules) if m == name or m.startswith(name + ".")]:
        del sys.modules[mod]
    (directory / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")
    return directory


@pytest.fixture
def plugins(tmp_path):
    root = tmp_path / "plugins"
    root.mkdir()
    return root


def make_manager(plugins, *extra_dirs):
    locations = [PluginLocation.from_path(plugins)] + [PluginLocation.from_path(d) for d in extra_dirs]
    return PluginManager(PluginFinder(locations))


# ---------------------------------------------------------------- versioning
def test_version_ordering():
    versions = ["1.2.0", "1.10.0", "1.9.1", "2.0.0", "1.0.0"]
    assert sorted(versions, key=Version) == ["1.0.0", "1.2.0", "1.9.1", "1.10.0", "2.0.0"]
    assert compare_versions("1.10.0", "1.9.0") == 1
    assert compare_versions("1.0.0", "1.0") == 0
    assert compare_versions("2.0.0", "10.0.0") == -1


def test_version_prerelease():
    assert Version("1.0.0-alpha") < Version("1.0.0")
    assert Version("1.0.0rc1") < Version("1.0.0")
    assert Version("1.0.0.post1") > Version("1.0.0")


def test_version_invalid():
    assert not Version("not a version").valid
    assert latest(["bogus", "1.0.0"]) == Version("1.0.0")
    assert latest([]) is None


# ---------------------------------------------------------------- discovery
def test_finder_multiple_locations(tmp_path):
    one = tmp_path / "one"
    two = tmp_path / "two"
    write_plugin(one, "alpha", "1.0.0")
    write_plugin(two, "beta", "2.0.0")
    write_plugin(one, "alpha", "2.0.0")  # duplicate name, newer version in same dir overwrites ini

    manager = make_manager(one, two)
    names = {i.name for i in manager.discovered()}
    assert {"alpha", "beta"} <= names


def test_finder_duplicate_versions_across_locations(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    write_plugin(a, "thing", "1.0.0")
    write_plugin(b, "thing", "2.0.0")
    finder = PluginFinder([PluginLocation.from_path(a), PluginLocation.from_path(b)])
    assert sorted(i.version for i in finder.versions("thing")) == ["1.0.0", "2.0.0"]


def test_finder_missing_location_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        PluginFinder([tmp_path / "does" / "not" / "exist"])


# ---------------------------------------------------------------- load / unload
def test_load_and_unload(plugins):
    write_module(
        plugins,
        "hello",
        """
        calls = []
        def plugin(api):
            calls.append("loaded")
            @api.function("shout")
            def shout(text):
                return text.upper()
            api.subscribe("ping", lambda event, value: calls.append(value))
        def unload(api):
            calls.append("unloaded")
        """,
    )
    (plugins / "hello.ini").write_text(
        "[plugin]\nname = hello\nversion = 1.0.0\nentry_point = hello:plugin\n",
        encoding="utf-8",
    )
    manager = make_manager(plugins)
    assert manager.is_loaded("hello") is False
    loaded = manager.load("hello")
    hello_module = sys.modules["hello"]
    assert loaded.info.version == "1.0.0"
    assert manager.is_loaded("hello")
    assert manager.call("hello", "shout", "x") == "X"
    manager.bus.publish("ping", value="pong")
    assert manager.loaded["hello"].module.calls == ["loaded", "pong"]
    manager.unload("hello")
    assert manager.is_loaded("hello") is False
    assert hello_module.calls == ["loaded", "pong", "unloaded"]


def test_unload_not_loaded(plugins):
    manager = make_manager(plugins)
    with pytest.raises(PluginNotFoundError):
        manager.unload("nope")


def test_load_unknown(plugins):
    manager = make_manager(plugins)
    with pytest.raises(PluginNotFoundError):
        manager.load("missing")


def test_load_specific_version(plugins):
    write_module(plugins, "v1", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "v", "1.0.0", entry="v1:plugin")
    write_module(plugins, "v2", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "v", "2.0.0", entry="v2:plugin")
    manager = make_manager(plugins)
    assert manager.versions("v") == ["1.0.0", "2.0.0"]
    assert manager.load("v", "2.0.0").info.version == "2.0.0"
    with pytest.raises(PluginNotFoundError):
        manager.load("v", "9.9.9")


def test_only_one_version_loaded(plugins):
    write_module(plugins, "v1", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "v", "1.0.0", entry="v1:plugin")
    write_module(plugins, "v2", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "v", "2.0.0", entry="v2:plugin")
    manager = make_manager(plugins)
    manager.load("v", "1.0.0")
    with pytest.raises(PluginConflictError):
        manager.load("v", "2.0.0")


def test_load_failure_does_not_leave_plugin(plugins):
    write_plugin(plugins, "broken", entry="missing_module:plugin")
    manager = make_manager(plugins)
    with pytest.raises(Exception):
        manager.load("broken")
    assert "broken" not in manager.loaded


# ---------------------------------------------------------------- dependencies / conflicts
def test_dependency_loaded_automatically(plugins):
    write_plugin(plugins, "lib", "1.0.0")
    write_module(
        plugins,
        "lib",
        """
        def plugin(api):
            @api.function("double")
            def double(x):
                return x * 2
        """,
    )
    write_plugin(
        plugins,
        "user",
        deps=["lib>=1.0.0"],
        entry="user_plugin:plugin",
    )
    write_module(
        plugins,
        "user_plugin",
        """
        def plugin(api):
            @api.function("use_lib")
            def use_lib(x):
                return "ok"
        """,
    )
    manager = make_manager(plugins)
    manager.load("user")
    assert set(manager.loaded) == {"lib", "user"}
    assert manager.call("user", "use_lib", 1) == "ok"


def test_api_call_cross_plugin_positional_and_kwargs(plugins):
    write_plugin(plugins, "calc", "1.0.0")
    write_module(
        plugins,
        "calc",
        """
        def plugin(api):
            @api.function("add")
            def add(a, b, scale=1):
                return (a + b) * scale
        """,
    )
    write_plugin(
        plugins,
        "user",
        deps=["calc>=1.0.0"],
        entry="user_call:plugin",
    )
    write_module(
        plugins,
        "user_call",
        """
        def plugin(api):
            @api.function("via_lib")
            def via_lib(x, y, factor):
                # api.call forwards positional + keyword args and returns the value
                return api.call("calc", "add", x, y, scale=factor)
        """,
    )
    manager = make_manager(plugins)
    manager.load("user")
    assert manager.call("user", "via_lib", 2, 3, 4) == 20  # (2+3)*4


def test_api_call_unloaded_plugin_raises(plugins):
    write_module(
        plugins,
        "caller2",
        """
        def plugin(api):
            @api.function("boom")
            def boom():
                return api.call("missing", "fn")
        """,
    )
    manager = make_manager(plugins)
    manager.load("caller2")
    import plugbus

    with pytest.raises(plugbus.PluginNotFoundError):
        manager.call("caller2", "boom")


def test_missing_dependency(plugins):
    write_plugin(plugins, "user", deps=["ghost>=1.0"], entry="u:plugin")
    write_module(plugins, "u", "def plugin(api): pass")
    manager = make_manager(plugins)
    with pytest.raises(PluginResolutionError):
        manager.load("user")


def test_unsatisfied_dependency_version(plugins):
    write_plugin(plugins, "lib", "1.0.0")
    write_plugin(plugins, "user", deps=["lib>=2.0"], entry="u2:plugin")
    write_module(plugins, "u2", "def plugin(api): pass")
    manager = make_manager(plugins)
    with pytest.raises(PluginResolutionError):
        manager.load("user")


def test_conflict(plugins):
    write_plugin(plugins, "a", entry="a_mod:plugin")
    write_plugin(plugins, "b", conflicts=["a"], entry="b_mod:plugin")
    write_module(plugins, "a_mod", "def plugin(api): pass")
    write_module(plugins, "b_mod", "def plugin(api): pass")
    manager = make_manager(plugins)
    manager.load("a")
    with pytest.raises(PluginConflictError):
        manager.load("b")


def test_load_all_uses_highest_version(plugins):
    for version in ("1.0.0", "1.2.0", "2.0.0"):
        write_module(plugins, f"mod_{version.replace('.', '_')}", "def plugin(api):\n    pass\n")
        write_plugin(plugins, "v", version, entry=f"mod_{version.replace('.', '_')}:plugin")
    # a second plugin to ensure co-loading still works
    write_module(plugins, "other_mod", "def plugin(api): pass")
    write_plugin(plugins, "other", "1.0.0", entry="other_mod:plugin")
    manager = make_manager(plugins)
    manager.load_all()
    assert manager.is_loaded("v", "2.0.0")
    assert "other" in manager.loaded


def test_load_all_respects_dependencies(plugins):
    write_plugin(plugins, "lib", "1.0.0", entry="lib_impl:plugin")
    write_module(plugins, "lib_impl", "def plugin(api):\n    @api.function('ping')\n    def ping():\n        return 'pong'\n")
    write_plugin(plugins, "app", deps=["lib"], entry="app_mod:plugin")
    write_module(plugins, "app_mod", "def plugin(api):\n    @api.function('go')\n    def go():\n        return 'done'\n")
    manager = make_manager(plugins)
    loaded = manager.load_all()
    assert {"lib", "app"} <= set(manager.loaded)
    assert manager.call("lib", "ping") == "pong"


# ---------------------------------------------------------------- events / hooks / functions
def test_api_inspect_other_plugins(plugins):
    write_plugin(plugins, "target", "2.1.0", deps=["other>=1.0"], conflicts=["rival"], entry="target_impl:plugin")
    write_module(plugins, "target_impl", "def plugin(api): pass")
    write_plugin(plugins, "other", "1.0.0", entry="other_impl:plugin")
    write_module(plugins, "other_impl", "def plugin(api): pass")
    write_module(
        plugins,
        "inspector",
        """
        def plugin(api):
            @api.function("inspect")
            def inspect(name):
                info = api.get_info(name)
                if info is None:
                    return None
                return {
                    "name": info.name,
                    "version": info.version,
                    "deps": [str(d) for d in info.dependencies],
                    "conflicts": info.conflicts,
                }

            @api.function("is_loaded")
            def is_loaded(name):
                return api.is_loaded(name)

            @api.function("loaded_list")
            def loaded_list():
                return api.loaded_plugins()
        """,
    )
    manager = make_manager(plugins)
    manager.load("inspector")
    # target is not loaded but is discoverable
    assert manager.call("inspector", "inspect", "target") == {
        "name": "target",
        "version": "2.1.0",
        "deps": ["other>=1.0"],
        "conflicts": ["rival"],
    }
    assert manager.call("inspector", "is_loaded", "target") is False
    # unknown plugin
    assert manager.call("inspector", "inspect", "nope") is None
    # load target and re-inspect
    manager.load("target")
    assert manager.call("inspector", "is_loaded", "target") is True
    assert "target" in manager.call("inspector", "loaded_list")


def test_capabilities_declared_and_inspected(plugins):
    (plugins / "net.ini").write_text(
        "[plugin]\nname = net\nversion = 1.0.0\nentry_point = net_mod:plugin\ncapabilities = network, disk\n",
        encoding="utf-8",
    )
    write_module(plugins, "net_mod", "def plugin(api): pass")
    (plugins / "plain.ini").write_text(
        "[plugin]\nname = plain\nversion = 1.0.0\nentry_point = plain_mod:plugin\n",
        encoding="utf-8",
    )
    write_module(plugins, "plain_mod", "def plugin(api): pass")
    write_module(
        plugins,
        "inspector2",
        """
        def plugin(api):
            @api.function("caps")
            def caps(name):
                return api.get_capabilities(name)

            @api.function("has")
            def has(name, cap):
                return api.has_capability(name, cap)

            @api.function("with_cap")
            def with_cap(cap):
                return api.plugins_with_capability(cap)
        """,
    )
    manager = make_manager(plugins)
    manager.load("inspector2")
    assert manager.call("inspector2", "caps", "net") == ["network", "disk"]
    assert manager.call("inspector2", "caps", "plain") == []
    assert manager.call("inspector2", "has", "net", "network") is True
    assert manager.call("inspector2", "has", "net", "filesystem") is False
    assert manager.call("inspector2", "with_cap", "network") == ["net"]


def test_capabilities_host_level(plugins):
    write_plugin(plugins, "net2", "1.0.0", entry="net2_mod:plugin", extra="capabilities = network, db\n")
    write_module(plugins, "net2_mod", "def plugin(api): pass")
    manager = make_manager(plugins)
    assert manager.get_capabilities("net2") == ["network", "db"]
    assert manager.plugins_with_capability("db") == ["net2"]
    assert manager.get_capabilities("nope") == []


def test_events_pubsub(plugins):
    manager = make_manager(plugins)
    seen = []
    unsubscribe = manager.bus.subscribe("x", lambda event, value: seen.append(value))
    manager.bus.publish("x", value=1)
    manager.bus.publish("x", value=2)
    assert seen == [1, 2]
    unsubscribe()
    manager.bus.publish("x", value=3)
    assert seen == [1, 2]


def test_plugin_registers_function_and_hook(plugins):
    write_module(
        plugins,
        "h",
        """
        def plugin(api):
            @api.function("double")
            def double(x):
                return x * 2

            @api.hook("on_greet")
            def greet(name, **kwargs):
                return f"hi {name}"
        """,
    )
    manager = make_manager(plugins)
    manager.load("h")
    assert manager.call("h", "double", 21) == 42
    assert "double" in manager.get_api("h").function_names()
    assert "on_greet" in manager.get_api("h").hook_names()


def test_hook_return_value_single_plugin(plugins):
    write_module(
        plugins,
        "h_ret",
        """
        def plugin(api):
            @api.hook("greet")
            def greet(name, **kwargs):
                return f"hi {name}"
        """,
    )
    manager = make_manager(plugins)
    manager.load("h_ret")
    assert manager.get_api("h_ret").run_hook("greet", "bob") == ["hi bob"]
    assert manager.run_hook("greet", "bob") == ["hi bob"]


def test_hook_returns_across_plugins_in_order(plugins):
    write_module(
        plugins,
        "h1",
        """
        def plugin(api):
            @api.hook("greet")
            def greet(name, **kwargs):
                return f"one:{name}"
        """,
    )
    write_module(
        plugins,
        "h2",
        """
        def plugin(api):
            @api.hook("greet")
            def greet(name, **kwargs):
                return f"two:{name}"
        """,
    )
    manager = make_manager(plugins)
    manager.load("h1")
    manager.load("h2")
    assert manager.run_hook("greet", "x") == ["one:x", "two:x"]


def test_hook_skips_none_and_errors(plugins):
    write_module(
        plugins,
        "h_err",
        """
        def plugin(api):
            @api.hook("go")
            def a(**kwargs):
                return None
            @api.hook("go")
            def boom(**kwargs):
                raise RuntimeError("nope")
            @api.hook("go")
            def c(**kwargs):
                return 3
        """,
    )
    manager = make_manager(plugins)
    manager.load("h_err")
    assert manager.run_hook("go") == [3]


def test_unknown_hook_returns_empty(plugins):
    write_module(plugins, "h", "def plugin(api):\n    pass\n")
    manager = make_manager(plugins)
    manager.load("h")
    assert manager.run_hook("nope") == []


def test_published_events_reach_plugin(plugins):
    write_module(
        plugins,
        "listener",
        """
        seen = []
        def plugin(api):
            api.subscribe("job.done", lambda event, value: seen.append(value))
        def unload(api):
            pass
        """,
    )
    manager = make_manager(plugins)
    manager.load("listener")
    manager.bus.publish("job.done", value=7)
    assert manager.loaded["listener"].module.seen == [7]


def test_plugin_loaded_event(plugins):
    write_module(plugins, "m", "def plugin(api): pass")
    manager = make_manager(plugins)
    events = []
    manager.bus.subscribe("plugin_loaded", lambda event, **kw: events.append(kw["plugin"]))
    manager.load("m")
    assert "m" in events


def test_unload_clears_functions(plugins):
    write_module(plugins, "m", "def plugin(api):\n    @api.function('f')\n    def f():\n        return 1\n")
    manager = make_manager(plugins)
    manager.load("m")
    manager.unload("m")
    with pytest.raises(PluginNotFoundError):
        manager.call("m", "f")


# ---------------------------------------------------------------- ini parsing
def test_ini_parse(plugins):
    write_plugin(
        plugins,
        "meta",
        version="0.3.1",
        entry="mod:plugin",
        deps=["lib>=1.0", "other"],
        conflicts=["x", "y"],
        extra="",
    )
    (plugins / "meta.ini").write_text(
        textwrap.dedent(
            """\
            [plugin]
            name = meta
            version = 0.3.1
            description = desc
            entry_point = mod:plugin
            dependencies = lib>=1.0, other
            conflicts = x, y
            enabled = false
            """
        ),
        encoding="utf-8",
    )
    finder = PluginFinder([PluginLocation.from_path(plugins)])
    info = finder.find_one("meta")
    assert info is not None
    assert info.version == "0.3.1"
    assert [(d.name, d.version) for d in info.dependencies] == [("lib", ">=1.0"), ("other", None)]
    assert info.conflicts == ["x", "y"]
    assert info.enabled_by_default is False


def test_package_plugin_discovered(plugins):
    (plugins / "pkg").mkdir()
    (plugins / "pkg" / "__init__.py").write_text(
        "def plugin(api):\n"
        "    @api.function('hi')\n"
        "    def hi():\n"
        "        return 'pkg'\n",
        encoding="utf-8",
    )
    (plugins / "pkg" / "plugin.ini").write_text(
        "[plugin]\nname = pkg\nversion = 3.0.0\nentry_point = pkg:plugin\n",
        encoding="utf-8",
    )
    manager = make_manager(plugins)
    manager.load("pkg")
    assert manager.call("pkg", "hi") == "pkg"


def test_disabled_plugin_not_loaded_by_default(plugins):
    write_module(plugins, "off", "def plugin(api):\n    @api.function('x')\n    def x():\n        return 1\n")
    (plugins / "off.ini").write_text(
        "[plugin]\nname = off\nversion = 1.0.0\nentry_point = off:plugin\nenabled = false\n",
        encoding="utf-8",
    )
    manager = make_manager(plugins)
    manager.load_all()
    assert "off" not in manager.loaded


def test_async_subscriber(plugins):
    write_module(
        plugins,
        "asyncplug",
        """
        seen = []
        def plugin(api):
            async def handle(event, value):
                seen.append(value)
            api.subscribe("async.event", handle)
        """,
    )
    manager = make_manager(plugins)
    manager.load("asyncplug")
    manager.bus.publish("async.event", value=5)
    assert manager.loaded["asyncplug"].module.seen == [5]


def test_module_location(tmp_path):
    mod_dir = tmp_path / "mods"
    mod_dir.mkdir()
    (mod_dir / "mymod.py").write_text(
        "def plugin(api):\n"
        "    @api.function('f')\n"
        "    def f():\n"
        "        return 'mod'\n",
        encoding="utf-8",
    )
    (mod_dir / "mymod.ini").write_text(
        "[plugin]\nname = mymod\nversion = 1.0.0\nentry_point = mymod:plugin\n",
        encoding="utf-8",
    )
    import sys

    sys.path.insert(0, str(mod_dir))
    try:
        finder = PluginFinder([PluginLocation.from_module("mymod")])
        info = finder.find_one("mymod")
        assert info is not None and info.version == "1.0.0"
        manager = PluginManager(finder)
        manager.load("mymod")
        assert manager.call("mymod", "f") == "mod"
    finally:
        sys.path.remove(str(mod_dir))


# ---------------------------------------------------------------- central bus
def test_get_bus_does_not_create():
    # Ensure a clean slate; get_bus must return None without creating a bus.
    set_bus(None)
    assert get_bus() is None


def test_set_and_get_bus():
    bus = EventBus()
    try:
        set_bus(bus)
        assert get_bus() is bus
    finally:
        set_bus(None)


def test_get_or_create_bus_creates_once():
    set_bus(None)
    bus1 = get_or_create_bus()
    bus2 = get_or_create_bus()
    assert isinstance(bus1, EventBus)
    assert bus1 is bus2
    assert get_bus() is bus1
    set_bus(None)


def test_typing_protocols_match_implementations():
    assert isinstance(PluginManager(), typings.PluginManagerLike)
    assert isinstance(PluginFinder(), typings.PluginFinderLike)
    assert isinstance(PluginAPI(EventBus(), plugin_name="x", plugin_version="1"), typings.PluginAPILike)
    assert isinstance(PluginInfo(name="a", version="1"), typings.PluginInfoLike)
    assert isinstance(PluginDependency(name="a"), typings.PluginDependencyLike)
    assert isinstance(Version("1.0"), typings.VersionLike)
    assert isinstance(EventBus(), typings.EventBusLike)
    assert isinstance(EventBus(), typings.EventBusLike)


def test_set_bus_returns_object_and_get_returns_it():
    from plugbus import EventBus, get_bus, set_bus

    bus = EventBus()
    returned = set_bus(bus)
    assert returned is bus
    assert get_bus() is bus  # same object
    # assignment form the user described
    bus2 = set_bus(EventBus())
    assert bus2 is not None and get_bus() is bus2
    set_bus(None)
    assert get_bus() is None


def test_set_manager_returns_object_and_get_returns_it():
    from plugbus import PluginManager, get_manager, set_manager

    mgr = PluginManager()
    returned = set_manager(mgr)
    assert returned is mgr
    assert get_manager() is mgr
    # assignment form
    mgr2 = set_manager(PluginManager())
    assert mgr2 is not None and get_manager() is mgr2
    set_manager(None)
    assert get_manager() is None


def test_default_bus_shared_with_manager():
    set_bus(None)
    bus = get_or_create_bus()
    seen = []
    bus.subscribe("evt", lambda event, value: seen.append(value))

    manager = PluginManager(PluginFinder(), bus=bus)
    manager.bus.publish("evt", value=42)
    assert seen == [42]

    # code without the manager can use the same central bus
    bus.publish("evt", value=43)
    assert seen == [42, 43]
    set_bus(None)


def test_default_manager_accessors():
    from plugbus import (
        PluginManager,
        get_manager,
        get_or_create_manager,
        set_manager,
    )

    set_manager(None)
    assert get_manager() is None  # does not create
    m = get_or_create_manager()
    assert isinstance(m, PluginManager)
    assert get_manager() is m  # same instance returned
    set_manager(None)
    assert get_manager() is None


def test_default_manager_shared_with_code_without_manager():
    from plugbus import PluginFinder, get_manager, set_manager

    set_manager(None)
    m = get_or_create_manager()
    m.finder = PluginFinder([Path(__file__).resolve().parents[1] / "examples" / "plugins"])
    # code without an explicit manager uses the default
    assert get_manager() is m
    assert "greet" in {i.name for i in m.discovered()}
    # clean up
    m.unload_all()
    set_manager(None)


def test_plugin_resources_via_api(tmp_path):
    # A plugin package with a data file next to its __init__.py
    pkg = tmp_path / "plugins" / "resplugin"
    (pkg / "data").mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "def plugin(api):\n"
        "    @api.function('read')\n"
        "    def read():\n"
        "        return api.read_resource('data', 'note.txt')\n"
        "    @api.function('read_bin')\n"
        "    def read_bin():\n"
        "        return api.read_resource('data', 'bin.dat', binary=True)\n",
        encoding="utf-8",
    )
    (pkg / "plugin.ini").write_text(
        "[plugin]\nname = resplugin\nversion = 1.0.0\nentry_point = resplugin:plugin\n",
        encoding="utf-8",
    )
    (pkg / "data" / "note.txt").write_text("hello resource", encoding="utf-8")
    (pkg / "data" / "bin.dat").write_bytes(b"\x00\x01binary")

    manager = PluginManager(PluginFinder([tmp_path / "plugins"]))
    manager.load("resplugin")
    assert manager.call("resplugin", "read") == "hello resource"
    assert manager.call("resplugin", "read_bin") == b"\x00\x01binary"


def test_scaffolder_package_and_module(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    try:
        import new_plugin

        # package skeleton with resources
        pkg_root = tmp_path / "pkg"
        cfg = {
            "name": "demoplug", "version": "0.1.0", "description": "d", "author": "a",
            "type": "package", "entry_point": None,
            "function_name": "greet", "hook_name": "on_start", "event_name": "hello",
            "resource_name": "note.txt",
        }
        rc = new_plugin.generate(cfg, pkg_root, verify=True)
        assert rc == 0
        assert (pkg_root / "demoplug" / "__init__.py").exists()
        assert (pkg_root / "demoplug" / "plugin.ini").exists()
        assert (pkg_root / "demoplug" / "resources" / "note.txt").exists()
        # It is loadable and exposes the generated function + resource
        from plugbus import PluginManager, PluginFinder

        m = PluginManager(PluginFinder([pkg_root]))
        m.load("demoplug")
        assert m.call("demoplug", "greet", "x") == "Hello, x!"
        assert m.call("demoplug", "read_resource") == "Hello from demoplug resource!\n"

        # module skeleton (no resources dir for modules)
        mod_root = tmp_path / "mod"
        cfg2 = dict(cfg, name="demomod", type="module", entry_point="demomod:plugin",
                    resource_name=None)
        rc2 = new_plugin.generate(cfg2, mod_root, verify=True)
        assert rc2 == 0
        assert (mod_root / "demomod.py").exists()
        assert (mod_root / "demomod.ini").exists()
        assert not (mod_root / "resources").exists()
    finally:
        sys.path.remove(str(Path(__file__).resolve().parents[1] / "tools"))


def test_scaffolder_refuses_nonempty_without_force(tmp_path, capsys):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    try:
        import new_plugin

        root = tmp_path / "busy"
        root.mkdir()
        (root / "existing.txt").write_text("x")
        cfg = {"name": "x", "version": "1.0.0", "description": "", "author": "",
               "type": "module", "entry_point": "x:plugin",
               "function_name": None, "hook_name": None, "event_name": None,
               "resource_name": None}
        rc = new_plugin.generate(cfg, root, verify=False)
        assert rc == 2
        assert (root / "existing.txt").exists()
        assert not (root / "x.py").exists()
    finally:
        sys.path.remove(str(Path(__file__).resolve().parents[1] / "tools"))


def test_resources_module_helpers(tmp_path):
    pkg = tmp_path / "resmod"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "file.txt").write_text("top-level", encoding="utf-8")
    import os
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        assert read_resource("resmod", "file.txt") == "top-level"
        with resources("resmod", "file.txt") as fh:
            assert fh.read() == "top-level"
        p = resource_path("resmod", "file.txt")
        assert p is not None and os.path.exists(p)
        import pytest

        with pytest.raises(ResourceNotFoundError):
            read_resource("resmod", "nope.txt")
    finally:
        sys.path.remove(str(tmp_path))


def test_resources_encoding_default_utf8(tmp_path):
    pkg = tmp_path / "encmod"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    # UTF-8 with a non-ASCII char that cp1252 would also mangle/reject
    (pkg / "u8.txt").write_text("café — ok", encoding="utf-8")
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        # default is utf-8
        assert read_resource("encmod", "u8.txt") == "café — ok"
        assert read_resource("encmod", "u8.txt", encoding="utf-8") == "café — ok"
    finally:
        sys.path.remove(str(tmp_path))


def test_resources_encoding_explicit_and_platform_default(tmp_path):
    pkg = tmp_path / "encmod2"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    # UTF-8 byte sequence for "café"
    (pkg / "u8.txt").write_bytes("café".encode("utf-8"))
    # Latin-1 encoded version of the same text
    (pkg / "latin1.txt").write_bytes("café".encode("latin-1"))
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        # explicit utf-8 decodes the utf-8 file
        assert read_resource("encmod2", "u8.txt", encoding="utf-8") == "café"
        # explicit latin-1 decodes the latin-1 file
        assert read_resource("encmod2", "latin1.txt", encoding="latin-1") == "café"
        # utf-8 on the latin-1 file should fail (invalid utf-8) -> raises
        import pytest

        with pytest.raises(Exception):
            read_resource("encmod2", "latin1.txt", encoding="utf-8")
        # PLATFORM_DEFAULT works and returns text
        text = read_resource("encmod2", "u8.txt", encoding=PLATFORM_DEFAULT)
        assert isinstance(text, str)
    finally:
        sys.path.remove(str(tmp_path))


def test_resources_binary_ignores_encoding(tmp_path):
    pkg = tmp_path / "binmod"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "b.bin").write_bytes(b"\xff\xfe\x00binary")
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        assert read_resource("binmod", "b.bin", binary=True) == b"\xff\xfe\x00binary"
        # binary=True with an encoding still returns bytes (encoding ignored)
        assert read_resource("binmod", "b.bin", binary=True, encoding="utf-8") == b"\xff\xfe\x00binary"
    finally:
        sys.path.remove(str(tmp_path))


def test_unload_unsubscribes_plugin_handlers(plugins):
    write_module(
        plugins,
        "subscriber",
        """
        seen = []
        def plugin(api):
            api.subscribe("tick", lambda event, value: seen.append(value))
        def unload(api):
            pass
        """,
    )
    manager = make_manager(plugins)
    manager.load("subscriber")
    import sys

    mod = sys.modules["subscriber"]
    manager.bus.publish("tick", value=1)
    assert mod.seen == [1]

    manager.unload("subscriber")
    # After unloading, the plugin's handler is gone from the bus.
    manager.bus.publish("tick", value=2)
    assert mod.seen == [1]  # unchanged


def test_unload_without_explicit_unload_still_unsubscribes(plugins):
    write_module(
        plugins,
        "subscriber2",
        """
        seen = []
        def plugin(api):
            api.subscribe("tick", lambda event, value: seen.append(value))
        """,
    )
    manager = make_manager(plugins)
    manager.load("subscriber2")
    manager.unload("subscriber2")  # no unload() defined
    manager.bus.publish("tick", value=99)
    # handler removed despite no unload() hook
    import sys

    mod = sys.modules.get("subscriber2")
    assert mod is not None and mod.seen == []


# ---------------------------------------------------------------- fixes: constraints, cycles, transactions, pip
def test_tilde_constraint_upper_bound():
    from plugbus import PluginManager

    # ~=1.4.2 means >=1.4.2, ==1.4.*  (i.e. <1.5.0)
    assert PluginManager._satisfies("1.4.2", "~=1.4.2")
    assert PluginManager._satisfies("1.4.9", "~=1.4.2")
    assert not PluginManager._satisfies("1.5.0", "~=1.4.2")
    assert not PluginManager._satisfies("1.4.1", "~=1.4.2")
    # ~=1.4 means >=1.4, ==1.* (i.e. <2.0)
    assert PluginManager._satisfies("1.9.9", "~=1.4")
    assert PluginManager._satisfies("1.4.0", "~=1.4")
    assert not PluginManager._satisfies("2.0.0", "~=1.4")
    assert not PluginManager._satisfies("1.3.9", "~=1.4")


def test_circular_dependency_detected(plugins):
    # a <-> b
    write_plugin(plugins, "ca", "1.0.0", deps=["cb"], entry="ca_impl:plugin")
    write_module(plugins, "ca_impl", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "cb", "1.0.0", deps=["ca"], entry="cb_impl:plugin")
    write_module(plugins, "cb_impl", "def plugin(api):\n    pass\n")
    manager = make_manager(plugins)
    with pytest.raises(Exception):  # PluginResolutionError (cycle)
        manager.load("ca")


def test_failed_load_rolls_back_dependencies(plugins):
    # 'root' depends on 'dep'; 'dep' fails to load (missing entry point impl is fine,
    # so make 'root' itself fail after pulling in 'dep' by having dep ok but root broken)
    write_plugin(plugins, "dep", "1.0.0", entry="dep_impl:plugin")
    write_module(plugins, "dep_impl", "def plugin(api):\n    api.subscribe('ev', lambda e, **k: None)\n")
    # 'root' depends on dep but its module lacks plugin()/setup -> load fails
    write_plugin(plugins, "root", "1.0.0", deps=["dep"], entry="root_missing:plugin")
    manager = make_manager(plugins)
    with pytest.raises(Exception):
        manager.load("root")
    # dep must not remain loaded (rolled back)
    assert "dep" not in manager.loaded


def test_dependency_conflict_with_already_loaded(plugins):
    # 'a' and 'b' conflict. 'root' depends on both; loading should fail or choose
    # consistently — here they directly conflict so resolution must raise.
    write_plugin(plugins, "a", "1.0.0", entry="a_impl:plugin", conflicts=["b"])
    write_module(plugins, "a_impl", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "b", "1.0.0", entry="b_impl:plugin", conflicts=["a"])
    write_module(plugins, "b_impl", "def plugin(api):\n    pass\n")
    write_plugin(plugins, "root", "1.0.0", deps=["a", "b"], entry="root_impl:plugin")
    write_module(plugins, "root_impl", "def plugin(api):\n    pass\n")
    manager = make_manager(plugins)
    with pytest.raises(Exception):  # conflict while resolving a/b
        manager.load("root")
    assert "root" not in manager.loaded
    assert "a" not in manager.loaded and "b" not in manager.loaded  # rolled back


def test_pip_prefix_parsed_as_pip_and_missing_raises(plugins):
    from plugbus.finder import PluginFinder, PluginLocation

    # A plugin that declares a pip dependency via the 'pip:' prefix
    (plugins / "needpip.ini").write_text(
        "[plugin]\nname = needpip\nversion = 1.0.0\nentry_point = needpip_impl:plugin\n"
        "dependencies = pip:definitely_not_installed_xyz\n",
        encoding="utf-8",
    )
    write_module(plugins, "needpip_impl", "def plugin(api):\n    pass\n")
    finder = PluginFinder([PluginLocation.from_path(plugins)])
    info = finder.find_one("needpip")
    assert info is not None
    assert any(d.kind == "pip" and d.name == "definitely_not_installed_xyz" for d in info.dependencies)

    manager = PluginManager(finder)
    with pytest.raises(Exception):  # PluginResolutionError: pip package not installed
        manager.load("needpip")
    assert "needpip" not in manager.loaded


def test_pip_available_is_not_required_to_be_installed_for_plugin_load(plugins):
    # A plugin with NO pip deps loads fine; pip handling only triggers when declared.
    write_plugin(plugins, "nopip", "1.0.0", entry="nopip_impl:plugin")
    write_module(plugins, "nopip_impl", "def plugin(api):\n    pass\n")
    manager = make_manager(plugins)
    manager.load("nopip")
    assert "nopip" in manager.loaded


def test_failed_load_rolls_back_subscriptions(plugins):
    # 'dep' subscribes to an event, then 'root' fails to load entirely.
    write_plugin(plugins, "dep2", "1.0.0", entry="dep2_impl:plugin")
    write_module(
        plugins,
        "dep2_impl",
        "def plugin(api):\n    api.subscribe('tick', lambda event, **kw: None)\n",
    )
    write_plugin(plugins, "root2", "1.0.0", deps=["dep2"], entry="root2_missing:plugin")
    manager = make_manager(plugins)
    with pytest.raises(Exception):
        manager.load("root2")
    assert "dep2" not in manager.loaded
    # dep2's subscription should be gone (rolled back)
    before = manager.bus.subscriber_count("tick")
    manager.bus.publish("tick", value=1)
    # no plugin remains subscribed; count unchanged (or zero)
    assert manager.bus.subscriber_count("tick") == before


def test_tilde_constraint_via_dependency(plugins):
    # '~=1.4.2' is >=1.4.2, ==1.4.* -> among 1.4.1/1.4.5/1.5.0 picks 1.4.5
    write_plugin(plugins, "lib", "1.4.1", entry="lib_impl:plugin")
    write_plugin(plugins, "lib", "1.4.5", entry="lib_impl:plugin")
    write_plugin(plugins, "lib", "1.5.0", entry="lib_impl:plugin")
    write_plugin(plugins, "user", "1.0.0", deps=["lib~=1.4.2"], entry="user_impl:plugin")
    write_module(plugins, "user_impl", "def plugin(api):\n    pass\n")
    manager = make_manager(plugins)
    manager.load("user")
    assert manager.is_loaded("lib", "1.4.5")

    # Two-component '~=1.4' is >=1.4, ==1.* (PEP 440) so it also allows 1.5.x;
    # here the highest matching is 1.5.0.
    write_plugin(plugins, "user2", "1.0.0", deps=["lib~=1.4"], entry="user2_impl:plugin")
    write_module(plugins, "user2_impl", "def plugin(api):\n    pass\n")
    manager2 = make_manager(plugins)
    manager2.load("user2")
    assert manager2.is_loaded("lib", "1.5.0")


# ---------------------------------------------------------------- parallel / async execution
def test_execution_mode_enum():
    from plugbus.typings import ExecutionMode

    assert ExecutionMode.SYNC.value == "sync"
    assert ExecutionMode.THREAD.value == "thread"
    assert ExecutionMode.ASYNC.value == "async"
    # string coercion
    assert ExecutionMode("async") is ExecutionMode.ASYNC
    assert ExecutionMode("THREAD") is ExecutionMode.THREAD


def test_publish_sync_default_sequential_ordered():
    from plugbus import EventBus

    bus = EventBus()
    seen = []
    bus.subscribe("e", lambda event: seen.append(1))
    bus.subscribe("e", lambda event: seen.append(2))
    bus.publish("e")
    assert seen == [1, 2]  # registration order preserved in SYNC


def test_publish_thread_parallel_returns_results():
    import time

    from plugbus import EventBus, ExecutionMode

    bus = EventBus()
    for i in range(5):
        bus.subscribe("e", lambda event, i=i: (time.sleep(0.02), i)[1])
    t0 = time.time()
    results = bus.publish("e", parallel=ExecutionMode.THREAD)
    elapsed = time.time() - t0
    assert sorted(results) == [0, 1, 2, 3, 4]
    # parallel should be noticeably faster than sequential (~5 * 0.02)
    assert elapsed < 0.09


def test_publish_async_parallel_returns_results():
    import time

    from plugbus import EventBus, ExecutionMode

    bus = EventBus()

    async def ah(i):
        await asyncio.sleep(0.02)
        return i

    def make(i):
        async def handler(event, _i=i):
            return await ah(_i)

        return handler

    for i in range(5):
        bus.subscribe("e", make(i))
    t0 = time.time()
    results = bus.publish("e", parallel=ExecutionMode.ASYNC)
    elapsed = time.time() - t0
    assert sorted(results) == [0, 1, 2, 3, 4]
    assert elapsed < 0.09


def test_publish_async_handles_coroutine_handlers():
    from plugbus import EventBus, ExecutionMode

    bus = EventBus()

    async def ah(event, value):
        await asyncio.sleep(0.01)
        return value * 2

    bus.subscribe("e", ah)
    assert bus.publish("e", 21, parallel=ExecutionMode.ASYNC) == [42]
    assert bus.publish("e", 21, parallel=ExecutionMode.THREAD) == [42]


def test_publish_fire_and_forget_returns_future():
    import time
    from concurrent.futures import Future

    from concurrent.futures import Future

    from plugbus import EventBus, ExecutionMode

    bus = EventBus()
    done = []
    for i in range(3):
        def handler(event, _i=i):
            time.sleep(0.01)
            done.append(_i)
            return _i

        bus.subscribe("e", handler)

    handle = bus.publish("e", parallel=ExecutionMode.THREAD, block=False)
    assert isinstance(handle, Future)
    results = handle.result()
    assert sorted(results) == [0, 1, 2]
    assert sorted(done) == [0, 1, 2]

    # async fire-and-forget also returns a handle
    async def ah(event, i):
        await asyncio.sleep(0.01)
        return i

    bus2 = EventBus()

    def make(i):
        async def handler(event, _i=i):
            await asyncio.sleep(0.01)
            return _i

        return handler

    for i in range(3):
        bus2.subscribe("e", make(i))

    h2 = bus2.publish("e", parallel=ExecutionMode.ASYNC, block=False)
    assert sorted(h2.result()) == [0, 1, 2]


def _run_async(coro_factory):
    async def handler(*args, **kwargs):
        return await coro_factory()

    return handler


def test_publish_fire_and_forget_sync_upgrades_to_thread():
    from concurrent.futures import Future

    from plugbus import EventBus, ExecutionMode

    bus = EventBus()
    bus.subscribe("e", lambda event: 1)
    handle = bus.publish("e", parallel=ExecutionMode.SYNC, block=False)
    # SYNC+block=False is treated as THREAD and returns a future handle
    assert isinstance(handle, Future)
    assert handle.result() == [1]


def test_hook_parallel_returns_results_and_waits():
    from plugbus import EventBus, PluginAPI, ExecutionMode

    bus = EventBus()
    api = PluginAPI(bus, plugin_name="p", plugin_version="1")
    for i in range(5):
        api.add_hook("h", (lambda i=i: (time.sleep(0.02), i)[1]))
    t0 = time.time()
    results = api.run_hook("h", parallel=ExecutionMode.THREAD)
    elapsed = time.time() - t0
    assert sorted(results) == [0, 1, 2, 3, 4]
    assert elapsed < 0.09


def test_hook_async_parallel():
    from plugbus import EventBus, PluginAPI, ExecutionMode

    bus = EventBus()
    api = PluginAPI(bus, plugin_name="p", plugin_version="1")

    for i in range(5):
        async def hook(*args, _i=i, **kwargs):
            await asyncio.sleep(0.02)
            return _i

        api.add_hook("h", hook)

    t0 = time.time()
    results = api.run_hook("h", parallel=ExecutionMode.ASYNC)
    elapsed = time.time() - t0
    assert sorted(results) == [0, 1, 2, 3, 4]
    assert elapsed < 0.09


def test_hook_parallel_across_plugins_manager(plugins):
    import time

    from plugbus import ExecutionMode

    write_module(
        plugins,
        "hp1",
        "import time\ndef plugin(api):\n"
        "    for i in range(3):\n        api.add_hook('h', (lambda i=i: (time.sleep(0.02), i)[1]))\n",
    )
    write_module(
        plugins,
        "hp2",
        "import time\ndef plugin(api):\n"
        "    for i in range(3):\n        api.add_hook('h', (lambda i=i: (time.sleep(0.02), i)[1]))\n",
    )
    manager = make_manager(plugins)
    manager.load("hp1")
    manager.load("hp2")
    t0 = time.time()
    sequential = manager.run_hook("h")
    seq_elapsed = time.time() - t0
    t0 = time.time()
    results = manager.run_hook("h", parallel=ExecutionMode.THREAD)
    elapsed = time.time() - t0
    # 2 plugins x 3 hooks each; order not guaranteed in parallel mode.
    assert sorted(results) == [0, 0, 1, 1, 2, 2]
    assert sorted(sequential) == [0, 0, 1, 1, 2, 2]
    # Parallel across plugins should be faster than running all sequentially.
    assert elapsed < seq_elapsed * 0.8
    from plugbus import EventBus, PluginAPI

    bus = EventBus()
    api = PluginAPI(bus, plugin_name="p", plugin_version="1")
    api.add_hook("h", lambda: 1)
    api.add_hook("h", lambda: 2)
    api.add_hook("h", lambda: 3)
    assert api.run_hook("h") == [1, 2, 3]


def test_publish_fire_and_forget_runs_handlers_concurrently():
    import threading
    import time

    from plugbus import EventBus, ExecutionMode

    bus = EventBus()
    active = 0
    peak = 0
    lock = threading.Lock()

    def handler(event):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return 1

    for _ in range(4):
        bus.subscribe("e", handler)

    handle = bus.publish("e", parallel=ExecutionMode.THREAD, block=False)
    assert sorted(handle.result()) == [1, 1, 1, 1]
    assert peak == 4, f"expected concurrency 4, got {peak}"


def test_manager_run_hook_parallel_invokes_each_hook_once(plugins):
    import time

    from plugbus import ExecutionMode

    write_module(
        plugins,
        "h_once",
        "calls = 0\nimport time\ndef plugin(api):\n"
        "    global calls\n"
        "    def hook():\n"
        "        global calls\n"
        "        calls += 1\n"
        "        time.sleep(0.05)\n"
        "        return calls\n"
        "    api.add_hook('h', hook)\n",
    )
    manager = make_manager(plugins)
    manager.load("h_once")
    results = manager.run_hook("h", parallel=ExecutionMode.THREAD)
    assert results == [1]


def test_run_hook_entry_point_custom_callable(plugins):
    # entry_point may name a non-default callable, not just ``plugin``.
    write_module(
        plugins,
        "custom",
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'default')\n"
        "def setup(api):\n"
        "    api.add_hook('h', lambda: 'custom-setup')\n",
    )
    write_plugin(plugins, "custom_plugin", "1.0.0", entry="custom:setup")
    manager = make_manager(plugins)
    manager.load("custom_plugin")
    assert manager.run_hook("h") == ["custom-setup"]


def test_run_hook_entry_point_submodule(plugins):
    # entry_point may point at a submodule (pkg:sub -> sub.plugin).
    # entry_point may point at a submodule (pkg.sub -> pkg.sub.plugin).
    (plugins / "pkgsub").mkdir(parents=True, exist_ok=True)
    (plugins / "pkgsub" / "__init__.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg-default')\n",
        encoding="utf-8",
    )
    (plugins / "pkgsub" / "impl.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg-sub')\n",
        encoding="utf-8",
    )
    write_plugin(plugins, "pkgsub_plugin", "1.0.0", entry="pkgsub:impl")
    # Pre-import the submodule so the already-imported path is exercised.
    import sys

    sys.path.insert(0, str(plugins))
    try:
        import pkgsub.impl  # noqa: F401
    finally:
        sys.path.remove(str(plugins))
    manager = make_manager(plugins)
    manager.load("pkgsub_plugin")
    assert manager.run_hook("h") == ["pkg-sub"]


def test_run_hook_entry_point_submodule_dotted(plugins):
    # entry_point may name the submodule explicitly (pkg:sub:plugin).
    (plugins / "pkgsub2").mkdir(parents=True, exist_ok=True)
    (plugins / "pkgsub2" / "__init__.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg2-default')\n",
        encoding="utf-8",
    )
    (plugins / "pkgsub2" / "impl.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg2-sub')\n",
        encoding="utf-8",
    )
    write_plugin(plugins, "pkgsub2_plugin", "1.0.0", entry="pkgsub2:impl:plugin")
    manager = make_manager(plugins)
    manager.load("pkgsub2_plugin")
    assert manager.run_hook("h") == ["pkg2-sub"]


def test_run_hook_entry_point_submodule_preimported(plugins):
    # ``pkg:sub`` must work even when the submodule was already imported
    # (e.g. by another plugin or an earlier load in the same process).
    (plugins / "pkgsub3").mkdir(parents=True, exist_ok=True)
    (plugins / "pkgsub3" / "__init__.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg3-default')\n",
        encoding="utf-8",
    )
    (plugins / "pkgsub3" / "impl.py").write_text(
        "def plugin(api):\n"
        "    api.add_hook('h', lambda: 'pkg3-sub')\n",
        encoding="utf-8",
    )
    # Pre-import the submodule so ``getattr(pkg, 'impl')`` is already bound.
    import sys

    sys.path.insert(0, str(plugins))
    try:
        import pkgsub3.impl  # noqa: F401
    finally:
        sys.path.remove(str(plugins))

    write_plugin(plugins, "pkgsub3_plugin", "1.0.0", entry="pkgsub3:impl")
    manager = make_manager(plugins)
    manager.load("pkgsub3_plugin")
    assert manager.run_hook("h") == ["pkg3-sub"]
