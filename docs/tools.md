# Tools

## `tools/new_plugin.py` — plugin scaffolding

See [new-plugin.md](new-plugin.md) for the interactive/non-interactive scaffolding
wizard that generates a plugin skeleton (package or module) with functions, hooks,
events, and (for packages) a resources directory, and verifies it loads.

## `tools/scan_capabilities.py` (optional, not shipped in the wheel)

A standalone, read-only static analyzer that infers *possible* plugin capabilities
from a plugin's Python source using `ast`. It does not execute the plugin and is a
heuristic aid — not a security boundary. It lives outside the installed package,
so it is not part of the library API.

Run it against a file or a directory:

```powershell
python tools/scan_capabilities.py path/to/plugin.py
python tools/scan_capabilities.py path/to/plugins_dir
python tools/scan_capabilities.py path/to/plugins_dir --ini --json
```

Options:

- `--json` — machine-readable output (per-file capabilities, evidence, declared/
  undeclared/unused, unknown dynamic imports).
- `--ini` — when given a directory, look for adjacent/plugin INI `capabilities` and
  report `undeclared` (inferred but not declared) and `unused` (declared but not
  inferred).

What it detects:

- Imports mapped to capabilities (`socket`/`requests` → `network`, `pathlib`/`os`
  → `disk`, `sqlite3` → `database`, `subprocess` → `process`, etc.) — low confidence.
- Call/attribute usage with import-alias resolution (`socket.socket`,
  `subprocess.run`, `Path.write_text`, `open(..., mode)` for write vs read) —
  higher confidence.
- In-code declarations (`CAPABILITIES = [...]`, `@capability("network")`, etc.).

What it does **not** do (by design, see the code docstring/comments):

- No dynamic/indirect imports (`getattr`, computed module names) are resolved —
  those are flagged as unknown.
- It reports presence of capability-related code, not that it executes; conditionals
  are not analyzed for reachability.
- It sees only the plugin's own source (not transitive third-party deps).
- Absence of a detected capability is not proof of absence.

It is intended for review/warning workflows (e.g. "this plugin uses network but
declares no `network` capability"), not for automatic access grants.