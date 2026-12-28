"""Interactively scaffold a new plugbus plugin.

This tool walks the user through creating a basic plugin skeleton that exercises
the features plugbus offers: name/version, an entry point (single module or
package), functions, hooks, event publication/subscription, and a resources
directory with a bundled data file.

Examples:
    python -m tools.new_plugin                  # interactive (default output dir: .)
    python -m tools.new_plugin myplugin         # interactive, output dir "myplugin"
    python -m tools.new_plugin myplugin --version 0.1.0 --type package
    python -m tools.new_plugin myplugin --non-interactive --function greet --hook on_start --event hello

The generated plugin is a valid plugbus plugin: it has a plugin.ini and a
Python entry point that registers a function, a hook, and an event handler, and
it includes a resources/ directory with a sample file. When possible, the tool
loads the result with :class:`plugbus.PluginManager` to verify it works.

This is a standalone helper (not part of the installed wheel). It does not
modify any existing plugin: it refuses to overwrite unless --force is given.
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
from pathlib import Path

NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def _ask(prompt: str, default: str | None = None) -> str:
    if default is not None:
        prompt = f"{prompt} [{default}]"
    else:
        prompt = f"{prompt}"
    suffix = " " if default is None else ""
    try:
        value = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        value = ""
    return value or (default or "")


def _ask_yes_no(prompt: str, default: bool = False) -> bool:
    suffix = " [Y/n]" if default else " [y/N]"
    try:
        value = input(f"{prompt}{suffix}: ").strip().lower()
    except EOFError:
        value = ""
    if value == "":
        return default
    return value in ("y", "yes", "true", "on")


def _validate_name(name: str) -> bool:
    return bool(NAME_RE.match(name))


def _validate_version(version: str) -> bool:
    from plugbus.versioning import Version

    try:
        Version(version)
        return True
    except Exception:
        return False


def _plural(items: list[str]) -> str:
    return ", ".join(items) if items else "(none)"


def _choose_type() -> str:
    print("Plugin shape:")
    print("  1) package (a directory with __init__.py - recommended for resources/tests)")
    print("  2) single module (a single .py file)")
    return _ask("Choose shape [1]", "1")


def _collect_interactive(preset_name: str | None = None) -> dict:
    if preset_name is None:
        print("Let's create a new plugbus plugin.")
    while True:
        name = preset_name or _ask("Plugin name (lowercase, digits, underscore)")
        if _validate_name(name):
            break
        print("  Invalid name: use lowercase letters, digits, underscores (must start with a letter).")
        preset_name = None
    version = _ask("Version", "0.1.0")
    while not _validate_version(version):
        version = _ask("Valid version string (e.g. 0.1.0)", "0.1.0")

    shape = _choose_type()
    entry = None
    if shape == "2":
        entry = f"{name}:plugin"

    description = _ask("Description (optional)")
    author = _ask("Author (optional)")

    print("\nFeatures to include in the skeleton (press Enter to accept each default):")
    want_function = _ask_yes_no("Include a sample function?", True)
    function_name = _ask("Function name", "greet") if want_function else None
    want_hook = _ask_yes_no("Include a sample hook?", True)
    hook_name = "on_start" if want_hook else None
    if want_hook:
        hook_name = _ask("Hook name", hook_name)
    want_event = _ask_yes_no("Include an event handler/publisher example?", True)
    event_name = "hello" if want_event else None
    if want_event:
        event_name = _ask("Event name", event_name)
    want_resources = _ask_yes_no("Include a resources/ directory with a sample file?", True)
    resource_name = "note.txt" if want_resources else None
    if want_resources:
        resource_name = _ask("Resource filename", resource_name)

    return {
        "name": name,
        "version": version,
        "description": description,
        "author": author,
        "type": "package" if shape == "1" else "module",
        "entry_point": entry,
        "function_name": function_name,
        "hook_name": hook_name,
        "event_name": event_name,
        "resource_name": resource_name,
    }


def _collect_non_interactive(args: argparse.Namespace) -> dict:
    return {
        "name": args.name,
        "version": args.version,
        "description": args.description or "",
        "author": args.author or "",
        "type": args.type,
        "entry_point": f"{args.name}:plugin" if args.type == "module" else None,
        "function_name": args.function,
        "hook_name": args.hook,
        "event_name": args.event,
        "resource_name": args.resource,
    }


def _build_module(cfg: dict) -> str:
    lines = [
        '"""Skeleton plugin generated by plugbus tools/new_plugin.py.',
        "",
        "Flesh out the functions/hooks/events below and add your own logic.",
        '"""',
        "",
        "",
        "def plugin(api):",
    ]
    if cfg["function_name"]:
        fn = cfg["function_name"]
        lines += [
            f"    @api.function({fn!r})",
            f"    def {fn}(name: str = 'world') -> str:",
            f"        return f'Hello, {{name}}!'",
            "",
        ]
    if cfg["hook_name"]:
        hk = cfg["hook_name"]
        lines += [
            f"    @api.hook({hk!r})",
            f"    def _{hk}(*args, **kwargs):",
            f"        # Handle the {hk!r} hook here; return a value if the caller expects one.",
            "        return None",
            "",
        ]
    if cfg["event_name"]:
        ev = cfg["event_name"]
        lines += [
            f"    api.subscribe({ev!r}, lambda event, *a, **kw: None)",
            "    # Example: publish the event from a function or another hook.",
        ]
        if cfg["function_name"]:
            fn = cfg["function_name"]
            lines += [
                "",
                f"    @api.function({fn + '_and_notify'!r})",
                f"    def {fn}_and_notify(name: str = 'world') -> str:",
                f"        message = {fn}(name)",
                f"        api.publish({ev!r}, name=name, message=message)",
                "        return message",
                "",
            ]
    if cfg["resource_name"] and cfg["type"] == "package":
        res = cfg["resource_name"]
        lines += [
            "    @api.function('read_resource')",
            f"    def read_resource() -> str:",
            f"        return api.read_resource('resources', {res!r})",
            "",
        ]
    lines += [
        "    # Example: expose the plugin's own metadata",
        "    api.publish('plugin_ready', plugin=api.plugin_name, version=api.plugin_version)",
        "",
        "",
        "def unload(api):",
        "    # Optional cleanup. Remove subscriptions/close resources here if needed.",
        "    pass",
        "",
    ]
    return "\n".join(lines)


def _build_package_init(cfg: dict) -> str:
    return _build_module(cfg)


def _write_ini(cfg: dict, is_package: bool) -> str:
    entry = cfg["entry_point"]
    if entry is None:
        # package: entry_point is the package name
        entry = cfg["name"]
    lines = [
        "[plugin]",
        f"name = {cfg['name']}",
        f"version = {cfg['version']}",
    ]
    if cfg["description"]:
        lines.append(f"description = {cfg['description']}")
    if cfg["author"]:
        lines.append(f"author = {cfg['author']}")
    lines.append(f"entry_point = {entry}")
    lines.append("enabled = true")
    lines.append("")
    return "\n".join(lines)


def _write_resources(cfg: dict, root: Path) -> None:
    if not cfg["resource_name"]:
        return
    if cfg["type"] != "package":
        # Resources live inside an importable package; a single-module plugin has
        # no package, so skip resource creation for the module shape.
        return
    res_dir = root / cfg["name"] / "resources"
    res_dir.mkdir(parents=True, exist_ok=True)
    (res_dir / cfg["resource_name"]).write_text(
        f"Hello from {cfg['name']} resource!\n", encoding="utf-8"
    )


def _write_plugin(root: Path, cfg: dict) -> list[Path]:
    """Create the skeleton; returns the list of created paths."""
    created: list[Path] = []
    is_package = cfg["type"] == "package"
    if is_package:
        pkg_dir = root / cfg["name"]
        pkg_dir.mkdir(parents=True, exist_ok=True)
        init = pkg_dir / "__init__.py"
        init.write_text(_build_package_init(cfg), encoding="utf-8")
        created.append(init)
        ini = pkg_dir / "plugin.ini"
        ini.write_text(_write_ini(cfg, is_package=True), encoding="utf-8")
        created.append(ini)
    else:
        mod = root / f"{cfg['name']}.py"
        mod.write_text(_build_module(cfg), encoding="utf-8")
        created.append(mod)
        ini = root / f"{cfg['name']}.ini"
        ini.write_text(_write_ini(cfg, is_package=False), encoding="utf-8")
        created.append(ini)

    _write_resources(cfg, root)
    if cfg["resource_name"] and is_package:
        created.append(root / cfg["name"] / "resources" / cfg["resource_name"])
    return created


def _verify(root: Path, cfg: dict) -> str | None:
    """Try loading the generated plugin; return an error string or None."""
    import os
    import sys

    # Ensure the parent of the plugin dir/module is importable.
    search = root
    if cfg["type"] == "package":
        module_name = cfg["name"]
    else:
        module_name = cfg["name"]

    # If root isn't on sys.path, add it (like the loader would).
    added = str(root) not in sys.path
    if added:
        sys.path.insert(0, str(root))
    try:
        from plugbus import PluginFinder, PluginManager

        manager = PluginManager(PluginFinder([root]))
        # If package, the ini lives inside the package dir; the finder scans it.
        loaded = manager.load(cfg["name"])
        if loaded is None:
            return "plugin did not load"
        return None
    except Exception as exc:  # noqa: BLE001 - report any verification failure
        return f"{type(exc).__name__}: {exc}"
    finally:
        if added:
            try:
                sys.path.remove(str(root))
            except ValueError:
                pass


def _print_summary(cfg: dict, root: Path, created: list[Path], error: str | None) -> None:
    print()
    print(f"Created plugin '{cfg['name']}' v{cfg['version']} ({cfg['type']}) in: {root}")
    print("Files:")
    for p in created:
        print(f"  - {p}")
    print("\nFeatures included:")
    print(f"  - function: {cfg['function_name'] or '(none)'}")
    print(f"  - hook:     {cfg['hook_name'] or '(none)'}")
    print(f"  - event:    {cfg['event_name'] or '(none)'}")
    print(f"  - resources: {cfg['resource_name'] or '(none)'}")
    print("\nNext steps:")
    print(f"  1. Flesh out the implementation in {cfg['name']}.py"
          if cfg["type"] == "module"
          else f"  1. Flesh out the implementation in {cfg['name']}/__init__.py")
    print("  2. Load it with plugbus, e.g.:")
    print("       from plugbus import PluginManager, PluginFinder")
    print(f"       m = PluginManager(PluginFinder([{str(root)!r}]))")
    print("       m.load_all()")
    if error:
        print(f"\nWarning: verification failed: {error}")
        print("(The skeleton may still be valid; check the entry point and imports.)")
    else:
        print("\nVerification: plugin loaded successfully.")


def generate(cfg: dict, root: Path, force: bool = False, verify: bool = True) -> int:
    # Refuse to overwrite non-empty target unless forced.
    if root.exists() and any(root.iterdir()) and not force:
        print(f"Error: {root} is not empty. Use --force to overwrite.", file=sys.stderr)
        return 2

    root.mkdir(parents=True, exist_ok=True)
    created = _write_plugin(root, cfg)
    error = _verify(root, cfg) if verify else None
    _print_summary(cfg, root, created, error)
    return 0 if error is None else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Scaffold a new plugbus plugin.")
    p.add_argument("name", nargs="?", help="Plugin name (and output dir name for packages/modules).")
    p.add_argument("--out", default=".", help="Output directory (default: current dir).")
    p.add_argument("--version", default="0.1.0", help="Plugin version (default: 0.1.0).")
    p.add_argument("--type", choices=["package", "module"], help="Plugin shape (skips prompt).")
    p.add_argument("--description", default="", help="Description.")
    p.add_argument("--author", default="", help="Author.")
    p.add_argument("--function", default=None, help="Name of a sample function to include.")
    p.add_argument("--hook", default=None, help="Name of a sample hook to include.")
    p.add_argument("--event", default=None, help="Name of a sample event to include.")
    p.add_argument("--resource", default=None, help="Filename of a sample resource to create.")
    p.add_argument(
        "--non-interactive",
        action="store_true",
        help="Use flags/defaults instead of prompting (requires --name).",
    )
    p.add_argument("--force", action="store_true", help="Overwrite if the output dir is non-empty.")
    p.add_argument("--no-verify", action="store_true", help="Skip loading the result to verify.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if args.non_interactive:
        if not args.name:
            print("Error: --non-interactive requires a plugin name.", file=sys.stderr)
            return 2
        cfg = _collect_non_interactive(args)
        root = Path(args.out)
    else:
        if args.name:
            cfg = _collect_interactive(preset_name=args.name)
        else:
            cfg = _collect_interactive()
        root = Path(args.out)

    # For non-interactive with type module, ensure entry point set.
    if cfg["type"] == "module" and not cfg["entry_point"]:
        cfg["entry_point"] = f"{cfg['name']}:plugin"

    return generate(cfg, root, force=args.force, verify=not args.no_verify)


if __name__ == "__main__":
    raise SystemExit(main())