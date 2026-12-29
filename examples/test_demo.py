"""Tests for the GUI demo app (examples/demo.py).

These exercise the demo's Tools-tab logic headlessly (no human interaction):
loading/unloading plugins through the app, running plugin functions via the
"Run plugin function" panel, and reading recent events from the "Events" view.

Run from the repository root, e.g.::

    uv run pytest examples/test_demo.py -q

Requires tkinter (a display; if none is available the tkinter tests skip).
"""

from __future__ import annotations

import importlib.util
import tkinter as tk
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parent / "plugins"


def _load_demo_module():
    """Import examples/demo.py as a module (it has a __main__ guard)."""
    path = Path(__file__).resolve().parent / "demo.py"
    spec = importlib.util.spec_from_file_location("plugbus_demo", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def demo():
    """Return the demo module; skip if tkinter can't create a display."""
    try:
        tk = pytest.importorskip("tkinter")
        root = tk.Tk()
    except Exception as exc:  # no display or tkinter unavailable
        pytest.skip(f"no display/tkinter available: {exc}")
    module = _load_demo_module()
    app = module.EditorApp(root)
    root.update()
    yield app, module, root
    root.destroy()


@pytest.fixture(autouse=True)
def _clean_plugins(demo):
    """Ensure each test starts with no example plugins loaded."""
    app, _module, _root = demo
    for name in list(app.manager.loaded):
        try:
            app.manager.unload(name)
        except Exception:  # noqa: BLE001
            pass
    root = _root
    root.update()
    yield


def test_app_builds_and_discovers_plugins(demo):
    app, module, root = demo
    names = {i.name for i in app.manager.discovered()}
    # The example plugins that make up the demo.
    assert {"clock", "greet", "wordcount", "eventshow", "strict_greeter"} <= names
    root.update()


def test_run_plugin_function_wordcount(demo):
    app, module, root = demo
    app.manager.load("wordcount")
    app.run_plugin_var.set("wordcount")
    app._refresh_functions()
    assert "wordcount" in list(app.run_func_combo["values"])
    app.run_func_var.set("wordcount")
    app.run_args_var.set("hello world foo")
    app.run_plugin_function()
    output = app.run_output.get("1.0", "end-1c")
    assert "-> 3" in output
    root.update()


def test_run_plugin_function_with_int_args(demo):
    app, module, root = demo
    app.manager.load("wordcount")
    app.run_plugin_var.set("wordcount")
    app._refresh_functions()
    # wordcount takes one string arg; verify comma/space arg parsing helper.
    assert app._parse_args("1, 2.5, three") == [1, 2.5, "three"]
    root.update()


def test_run_plugin_function_error_shown(demo):
    app, module, root = demo
    app.manager.load("wordcount")
    app.run_plugin_var.set("wordcount")
    app._refresh_functions()
    # Call a nonexistent function -> error should be shown, not raised.
    app.run_func_var.set("does_not_exist")
    app.run_args_var.set("")
    app.run_plugin_function()
    output = app.run_output.get("1.0", "end-1c")
    assert "error" in output.lower()
    root.update()


def test_events_tab_shows_recent_events(demo):
    app, module, root = demo
    app.manager.load("eventshow")
    app.manager.call("eventshow", "publish_demo", "hello gui")
    app.refresh_events()
    text = app.events_text.get("1.0", "end-1c")
    assert "demo.event" in text
    assert "hello gui" in text
    root.update()


def test_events_tab_when_eventshow_not_loaded(demo):
    app, module, root = demo
    # Ensure not loaded, then check the placeholder message.
    if app.manager.is_loaded("eventshow"):
        app.manager.unload("eventshow")
    app.refresh_events()
    text = app.events_text.get("1.0", "end-1c")
    assert "not loaded" in text
    root.update()


def test_tools_lists_discovered_and_autoloads(demo):
    app, module, root = demo
    # The Run-plugin combo should list discovered plugins (not just loaded ones).
    choices = list(app.run_plugin_combo["values"])
    assert any(c.startswith("wordcount") for c in choices)
    assert not app.manager.is_loaded("wordcount")
    # Selecting it fires the binding and auto-loads, populating functions.
    app.run_plugin_var.set("wordcount [available]")
    app.run_plugin_combo.event_generate("<<ComboboxSelected>>")
    root.update()
    assert app.manager.is_loaded("wordcount")
    assert "wordcount" in list(app.run_func_combo["values"])
    root.update()


def test_run_plugin_function_autoloads(demo):
    app, module, root = demo
    # Pick an unloaded plugin and run one of its functions directly.
    app.run_plugin_var.set("clock [available]")
    app._refresh_functions()
    app.run_func_var.set("now")
    app.run_args_var.set("")
    app.run_plugin_function()
    output = app.run_output.get("1.0", "end-1c")
    assert "clock.now" in output
    assert "Traceback" not in output and "error" not in output.lower()
    assert app.manager.is_loaded("clock")
    root.update()


def test_load_and_unload_plugin_via_app(demo):
    app, module, root = demo
    assert not app.manager.is_loaded("clock")
    ok, msg = app._try_load("clock")
    assert ok and app.manager.is_loaded("clock")
    ok, msg = app._try_unload("clock")
    assert ok and not app.manager.is_loaded("clock")
    root.update()


def test_conflict_surfaced_when_loading(demo):
    app, module, root = demo
    app.manager.load("greet")
    # strict_greeter conflicts with greet; the non-modal load should fail cleanly
    ok, msg = app._try_load("strict_greeter")
    assert not ok
    assert "conflict" in msg.lower()
    assert not app.manager.is_loaded("strict_greeter")
    root.update()