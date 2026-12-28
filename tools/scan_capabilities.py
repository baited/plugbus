"""Standalone static scanner for plugin capabilities.

This is a heuristic, read-only linter. It inspects a Python source file (or a
directory of plugin modules) with the :mod:`ast` module and infers *possible*
capabilities (e.g. network, disk, database) from imports, API usage, and
in-code declarations. It does NOT execute the code and is NOT a security
boundary -- treat its output as hints for review, not as proof.

It intentionally does not modify the plugbus plugin system. You can decide later
whether to wire it in.

Usage:
    python -m tools.scan_capabilities path/to/plugin.py
    python -m tools.scan_capabilities path/to/plugins_dir --json
    python -m tools.scan_capabilities plugin.py --declared ini_or_tags
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# Rule table: map (module, attribute chain) -> capability.
# Entries are deliberately conservative and data-driven so they can be extended.
# ---------------------------------------------------------------------------

# Module -> capability for import-level signals (high confidence when imported).
MODULE_CAPS: dict[str, str] = {
    "socket": "network",
    "ssl": "network",
    "http": "network",
    "urllib": "network",
    "urllib3": "network",
    "requests": "network",
    "aiohttp": "network",
    "ftplib": "network",
    "smtplib": "network",
    "xmlrpc": "network",
    "paramiko": "network",
    "os": "disk",  # os covers env/process too; refined by call rules below
    "pathlib": "disk",
    "io": "disk",
    "shutil": "disk",
    "tempfile": "disk",
    "sqlite3": "database",
    "psycopg": "database",
    "psycopg2": "database",
    "pymongo": "database",
    "redis": "database",
    "sqlalchemy": "database",
    "django": "database",
    "subprocess": "process",
    "multiprocessing": "process",
    "ctypes": "process",
    "signal": "process",
    "pickle": "untrusted_deserialization",
    "shelve": "untrusted_deserialization",
    "yaml": "parse",
    "jinja2": "parse",
    "lxml": "parse",
    "cryptography": "crypto",
    "hmac": "crypto",
}

# Specific call/attribute rules: ((module, attr), capability).
# attr == "" means the whole module. More specific entries win.
CALL_RULES: list[tuple[tuple[str, str], str]] = [
    (("os", "remove"), "disk"),
    (("os", "rmdir"), "disk"),
    (("os", "unlink"), "disk"),
    (("os", "rename"), "disk"),
    (("os", "system"), "process"),
    (("os", "popen"), "process"),
    (("shutil", ""), "disk"),
    (("pathlib", "write_text"), "disk"),
    (("pathlib", "write_bytes"), "disk"),
    (("pathlib", "unlink"), "disk"),
    (("pathlib", "rmdir"), "disk"),
    (("socket", "socket"), "network"),
    (("socket", "create_connection"), "network"),
    (("socket", "getaddrinfo"), "network"),
    (("subprocess", "run"), "process"),
    (("subprocess", "Popen"), "process"),
    (("subprocess", "call"), "process"),
    (("subprocess", "check_output"), "process"),
    # open() is special-cased to inspect the mode argument (read vs write).
]

# Capability implied merely by importing a module (lower precision than calls).
IMPORT_CAPS = {
    "os": None,  # handled by call rules; import alone is ambiguous
}

# In-code declaration conventions (module-level names / decorators).
DECLARATION_NAMES = {"CAPABILITIES", "PERMISSIONS", "EXPOSED_APIS", "CAPABILITY"}
DECORATOR_NAMES = {"capability", "permissions", "requires", "expose"}


@dataclass
class Evidence:
    capability: str
    source: str  # "import" | "call" | "declaration" | "dynamic-import"
    target: str  # what was seen, e.g. "socket.socket" or "CAPABILITIES"
    line: int
    confidence: str  # "high" | "low"
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "capability": self.capability,
            "source": self.source,
            "target": self.target,
            "line": self.line,
            "confidence": self.confidence,
            "note": self.note,
        }


@dataclass
class ScanReport:
    path: str
    capabilities: dict[str, list[Evidence]] = field(default_factory=dict)
    declared: set[str] = field(default_factory=set)
    undeclared: list[str] = field(default_factory=list)  # inferred but not declared
    unused: list[str] = field(default_factory=list)  # declared but not inferred
    unparsed: bool = False
    error: str | None = None
    unknown_dynamic_imports: list[dict[str, Any]] = field(default_factory=list)

    def add(self, cap: str, source: str, target: str, line: int, confidence: str, note: str = "") -> None:
        self.capabilities.setdefault(cap, []).append(
            Evidence(cap, source, target, line, confidence, note)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "capabilities": {c: [e.as_dict() for e in ev] for c, ev in sorted(self.capabilities.items())},
            "declared": sorted(self.declared),
            "undeclared": self.undeclared,
            "unused": self.unused,
            "unparsed": self.unparsed,
            "error": self.error,
            "unknown_dynamic_imports": self.unknown_dynamic_imports,
        }


class AliasFinder(ast.NodeVisitor):
    """Collect import aliases and in-code capability declarations."""

    def __init__(self) -> None:
        self.aliases: dict[str, tuple[str, list[str]]] = {}  # local -> (module, [orig attrs])
        self.declared: set[str] = set()
        self.dynamic_imports: list[dict[str, Any]] = []

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            self.aliases[local] = (alias.name, [])
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        for alias in node.names:
            if alias.name == "*":
                continue
            local = alias.asname or alias.name
            self.aliases[local] = (module, [alias.name])
        self.generic_visit(node)

    def _extract_constant_tags(self, value: ast.AST) -> list[str]:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return [value.value]
        if isinstance(value, (ast.List, ast.Tuple, ast.Set)):
            tags = []
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    tags.append(elt.value)
                else:
                    return []  # non-constant element -> not trustworthy
            return tags
        return []

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in DECLARATION_NAMES:
                tags = self._extract_constant_tags(node.value)
                if tags:
                    self.declared.update(t.lower() for t in tags)
                    continue
                # Non-constant: note it so the scanner doesn't silently miss it.
                self.dynamic_imports.append(
                    {
                        "reason": "declaration-not-constant",
                        "name": target.id,
                        "line": node.lineno,
                    }
                )
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.target.id in DECLARATION_NAMES and node.value is not None:
            tags = self._extract_constant_tags(node.value)
            if tags:
                self.declared.update(t.lower() for t in tags)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_decorators(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_decorators(node)
        self.generic_visit(node)

    def _visit_decorators(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for dec in node.decorator_list:
            name = None
            args: list[ast.AST] = []
            if isinstance(dec, ast.Name):
                name = dec.id
            elif isinstance(dec, ast.Attribute):
                name = dec.attr
            elif isinstance(dec, ast.Call):
                fn = dec.func
                if isinstance(fn, ast.Name):
                    name = fn.id
                elif isinstance(fn, ast.Attribute):
                    name = fn.attr
                args = list(dec.args)
            if name in DECORATOR_NAMES:
                for arg in args:
                    for tag in self._extract_constant_tags(arg):
                        self.declared.add(tag.lower())


def _resolve_name(
    node: ast.AST,
    aliases: dict[str, tuple[str, list[str]]],
) -> tuple[str | None, list[str], str]:
    """Resolve a Name/Attribute chain to (module, attribute chain, confidence).

    ``module`` is the imported module (e.g. ``os.path``) and ``attrs`` the full
    attribute chain below it (e.g. ``['getcwd']``). Confidence is "high" when the
    root resolves through an import alias, else "low" for unresolved/unknown.
    """
    if isinstance(node, ast.Name):
        if node.id in aliases:
            module, imported_attrs = aliases[node.id]
            # imported_attrs are attributes imported via `from x import y`.
            return module, list(imported_attrs), "high"
        # A bare builtin like open() or an unknown global.
        if node.id in _BUILTINS:
            return "builtins", [node.id], "high"
        return None, [], "low"
    if isinstance(node, ast.Attribute):
        module, attrs, conf = _resolve_name(node.value, aliases)
        attrs = attrs + [node.attr]
        if module is None:
            return None, [], "low"
        # If the root was `from x import y` with attrs, the module is x and
        # attrs already include y; appending further attributes is correct.
        return module, attrs, conf
    return None, [], "low"


_BUILTINS = {"open"}


def _constant_string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _rule_for_call(module: str | None, attrs: list[str]) -> str | None:
    if module is None:
        return None
    top = module.split(".")[0]
    chain = attrs
    # Check explicit (module, attr) rules; attr may be dotted.
    for (mod, attr), cap in CALL_RULES:
        if mod != top:
            continue
        attr_parts = attr.split(".") if attr else []
        if not attr_parts:
            return cap  # module-wide rule (e.g. shutil)
        if chain[: len(attr_parts)] == attr_parts or chain[-len(attr_parts) :] == attr_parts:
            return cap
    # Import-level fallback for modules where import alone is meaningful.
    if top in MODULE_CAPS and top not in IMPORT_CAPS:
        return MODULE_CAPS[top]
    if top in IMPORT_CAPS and IMPORT_CAPS[top]:
        return IMPORT_CAPS[top]
    return None


def scan_source(source: str, path: str = "<string>") -> ScanReport:
    report = ScanReport(path=path)
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        report.unparsed = True
        report.error = f"SyntaxError: {exc}"
        return report

    finder = AliasFinder()
    finder.visit(tree)

    # In-code declarations
    for tag in finder.declared:
        report.declared.add(tag)
        report.add(tag, "declaration", "CAPABILITIES/PERMISSIONS", 1, "high", "declared in code")

    # Walk for calls and imports (imports already handled for aliases; scan calls now)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == "importlib":
                # importlib.import_module(...)
                if len(node.args) == 1:
                    arg = node.args[0]
                    mod = _constant_string(arg)
                    if mod is not None:
                        top = mod.split(".")[0]
                        cap = MODULE_CAPS.get(top)
                        if cap:
                            report.add(cap, "dynamic-import", mod, node.lineno, "low")
                    else:
                        report.unknown_dynamic_imports.append(
                            {"reason": "importlib non-constant", "line": node.lineno}
                        )
                continue

            module, attrs, conf = _resolve_name(func, finder.aliases)
            top = module.split(".")[0] if module else None

            # open(...) mode inspection: only when the callee is literally `open`
            # (bare builtin or an alias resolved to builtins.open).
            is_open = (isinstance(func, ast.Name) and func.id == "open") or (
                isinstance(func, ast.Attribute) and func.attr == "open" and top in (None, "builtins")
            ) or (module == "builtins" and attrs[:1] == ["open"])
            if is_open:
                mode = None
                if len(node.args) >= 2:
                    mode = _constant_string(node.args[1])
                elif any(kw.arg == "mode" for kw in node.keywords):
                    for kw in node.keywords:
                        if kw.arg == "mode":
                            mode = _constant_string(kw.value)
                            break
                if mode is not None and any(c in mode for c in "wax+"):
                    report.add("disk", "call", "open", node.lineno, "high", f"write mode {mode!r}")
                elif mode is not None:
                    report.add("disk:read", "call", "open", node.lineno, "high", f"read mode {mode!r}")
                else:
                    report.add("disk", "call", "open", node.lineno, "low", "open mode unknown")
                continue

            cap = _rule_for_call(module, attrs)
            if cap:
                target = ".".join(x for x in [module] + attrs if x)
                report.add(cap, "call", target, node.lineno, conf)

    # Import-level fallback: modules imported but whose calls we didn't catch.
    seen_imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in seen_imports:
                    seen_imports.add(top)
                    cap = MODULE_CAPS.get(top)
                    if cap and top not in IMPORT_CAPS:
                        # Only add if no call evidence already covered it strongly.
                        report.add(cap, "import", alias.name, node.lineno, "low", "import-level hint")
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top and top not in seen_imports:
                seen_imports.add(top)
                cap = MODULE_CAPS.get(top)
                if cap and top not in IMPORT_CAPS:
                    report.add(cap, "import", node.module or top, node.lineno, "low", "import-level hint")

    for item in finder.dynamic_imports:
        report.unknown_dynamic_imports.append(item)

    _dedupe(report)
    return report


def _dedupe(report: ScanReport) -> None:
    """Keep all evidence but sort so high-confidence / call evidence comes first."""
    for cap, evs in report.capabilities.items():
        order = {"high": 0, "low": 1}
        evs.sort(key=lambda e: (order.get(e.confidence, 2), 0 if e.source == "call" else 1, e.line))
        report.capabilities[cap] = evs


def _mark_comparison(report: ScanReport, declared: set[str]) -> None:
    """Compare inferred capabilities against a declared set (e.g. from INI).

    ``declared`` here means the *authoritative* declared tags (INI or in-code).
    Inferred capabilities not in it are ``undeclared``; declared tags with no
    inferred evidence are ``unused`` (advisory only -- inference is imperfect).
    """
    inferred = set(report.capabilities)
    report.declared = set(declared)
    report.undeclared = sorted(inferred - report.declared)
    report.unused = sorted(report.declared - inferred)


def scan_path(path: Path) -> list[ScanReport]:
    reports: list[ScanReport] = []
    if path.is_dir():
        files = sorted(path.rglob("*.py"))
    else:
        files = [path]
    for f in files:
        if f.name == "__init__.py":
            # Still scan, but it's usually a package marker; include it.
            pass
        try:
            source = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            rep = ScanReport(path=str(f), unparsed=True, error=str(exc))
            reports.append(rep)
            continue
        rep = scan_source(source, path=str(f))
        reports.append(rep)
    return reports


def _load_declared_tags_from_ini(path: Path) -> set[str]:
    """Best-effort read of `capabilities` from a plugin ini file."""
    try:
        import configparser

        parser = configparser.ConfigParser(interpolation=None)
        parser.read(path, encoding="utf-8")
        if parser.has_section("plugin"):
            raw = parser["plugin"].get("capabilities", "")
            return {p.strip().lower() for p in raw.replace("\n", ",").split(",") if p.strip()}
    except Exception:
        pass
    return set()


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Heuristically scan plugin capabilities via ast (no execution).")
    parser.add_argument("paths", nargs="+", help="A .py file or directory of plugin files.")
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of a table.")
    parser.add_argument(
        "--ini",
        action="store_true",
        help="If a path is a directory, look for adjacent plugin.ini files to compare declared capabilities.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    paths = [Path(p) for p in args.paths]
    all_reports: list[ScanReport] = []
    for p in paths:
        if p.is_dir() and args.ini:
            # Pair each .py with a same-stem plugin.ini when present.
            files = sorted(p.rglob("*.py"))
            for f in files:
                ini = f.with_suffix(".ini")
                if not ini.exists() and (f.parent / "plugin.ini").exists():
                    ini = f.parent / "plugin.ini"
                declared = _load_declared_tags_from_ini(ini) if ini.exists() else set()
                rep = scan_source(f.read_text(encoding="utf-8"), path=str(f))
                if ini.exists():
                    _mark_comparison(rep, _load_declared_tags_from_ini(ini))
                all_reports.append(rep)
        else:
            all_reports.extend(scan_path(p))

    if args.json:
        out = {"reports": [r.to_dict() for r in all_reports]}
        print(json.dumps(out, indent=2))
        return 0

    any_cap = False
    for rep in all_reports:
        print(f"\n{rep.path}")
        if rep.unparsed:
            print(f"  !! unparsed: {rep.error}")
            continue
        if not rep.capabilities:
            print("  (no capabilities inferred)")
        for cap, evs in sorted(rep.capabilities.items()):
            any_cap = True
            tags = ", ".join(
                f"{e.target} (line {e.line}, {e.confidence}" + (f": {e.note}" if e.note else "") + ")"
                for e in evs
            )
            print(f"  {cap}: {tags}")
        if rep.declared:
            print(f"  declared in code: {', '.join(sorted(rep.declared))}")
        if rep.undeclared:
            print(f"  !! inferred but not declared: {', '.join(rep.undeclared)}")
        if rep.unused:
            print(f"  ? declared but not inferred: {', '.join(rep.unused)}")
        for item in rep.unknown_dynamic_imports:
            print(f"  ? dynamic/unknown: {item}")
    if not any_cap and not all(r.unparsed for r in all_reports):
        print("\nNo capabilities inferred.")
    return 0


if __name__ == "__main__":
    sys.exit(main())