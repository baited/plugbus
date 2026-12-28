# `tools/new_plugin.py` — scaffold a new plugin

An interactive (or non-interactive) wizard that generates a skeleton plugbus
plugin you can flesh out. It exercises the features plugbus offers: name/version,
an entry point (package or single module), functions, hooks, event
handling/publishing, and a bundled resources directory (for packages).

This is a standalone helper in `tools/`; it is **not** part of the installed
library (it is not in the wheel, though it is included in the sdist for
convenience).

## Interactive usage

```powershell
# from the repository root
python -m tools.new_plugin
python -m tools.new_plugin myplugin            # presets the name, asks the rest
python -m tools.new_plugin myplugin --out ./plugins
```

It prompts for:

- plugin name (validated: lowercase letters/digits/underscore, starts with a letter)
- version (validated with `plugbus.versioning.Version`; default `0.1.0`)
- shape: package (recommended, supports resources) or single module
- description, author
- whether to include a sample function (and its name), a sample hook (and its
  name), an event example (and event name), and a `resources/` directory with a
  sample file (packages only)

It then writes the skeleton and, by default, tries to **load it with
`PluginManager` to verify** it works, printing any verification error.

## Non-interactive usage

```powershell
python -m tools.new_plugin myplugin --non-interactive --type package ^
  --function greet --hook on_start --event hello --resource note.txt
```

Options:

| Flag | Description |
| --- | --- |
| `name` (positional) | Plugin name (and output dir for packages/modules). |
| `--out` | Output directory (default `.`). |
| `--version` | Version (default `0.1.0`). |
| `--type` | `package` or `module` (skips the shape prompt). |
| `--description`, `--author` | Metadata. |
| `--function`, `--hook`, `--event` | Sample function/hook/event names. |
| `--resource` | Sample resource filename (packages only; modules skip it). |
| `--non-interactive` | Use flags/defaults instead of prompting. |
| `--force` | Overwrite if the output directory is non-empty. |
| `--no-verify` | Skip loading the result to verify. |

## What it generates

- **Package**: `<name>/__init__.py` (the `plugin(api)` entry point with the
  selected function/hook/event/resource examples and an `unload(api)` stub) and
  `<name>/plugin.ini` (`entry_point = <name>` pointing at the package), plus
  `<name>/resources/<file>` when a resource was requested.
- **Module**: `<name>.py` and `<name>.ini` (`entry_point = <name>:plugin`).
  A single module has no package, so resources are not created for it (use a
  package if you need bundled resources via `importlib.resources`).

The generated skeleton registers the chosen function/hook and wires the event and
resource examples, so it demonstrates the relevant plugbus APIs. Edit the Python
to add real behavior.

## Safety

- Refuses to write into a non-empty directory unless `--force` is given.
- Verification failure (if the generated plugin won't load) is reported but the
  files are still written, with a hint to check the entry point/imports.

See also [tools.md](tools.md) for the capability scanner and
[plugin-authoring.md](plugin-authoring.md) for how to complete a plugin.