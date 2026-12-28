# Versioning

plugbus compares version strings with a PEP 440-ish subset.

## Syntax supported

`<release>` plus optional pre/post/dev markers:

```
[optional v]N(.N)*  [-_.]?(a|b|c|rc|alpha|beta|pre|preview)[._]?N?  [-_.]?post|rev|r[._]?N?  [-_.]?dev[._]?N?
```

Examples: `1.2.0`, `1.2`, `v1.2.0`, `1.0.0-alpha`, `1.0.0a1`, `1.0.0rc1`,
`1.0.0.post1`, `1.0.0-dev1`.

- Release components compare numerically, so `1.10.0 > 1.9.0` (not lexicographic).
- `1.0` == `1.0.0` (padded).
- Pre-releases sort before the final release (`rc1 < 1.0.0`).
- Post-releases sort after (`1.0.0.post1 > 1.0.0`).
- Dev releases sort before the corresponding release.
- The compatible-release operator `~=` follows PEP 440 and includes an upper
  bound:
  - `~=X.Y.Z` → `>=X.Y.Z, ==X.Y.*` (e.g. `~=1.4.2` allows `1.4.5`, not `1.5.0`).
  - `~=X.Y` → `>=X.Y, ==X.*` (e.g. `~=1.4` allows `1.5.0` but not `2.0.0`).
  Invalid strings (e.g. `bogus`) are "invalid": `Version.valid == False`, they
  sort after valid versions and are not equal to other invalid versions.

## API

```python
from plugbus import Version, compare_versions, latest

Version("1.10.0") > Version("1.9.0")        # True
compare_versions("1.10.0", "1.9.0")          # 1
compare_versions("1.0.0", "1.0")             # 0
compare_versions("bad", "1.0.0")             # -1 (invalid sorts last)
latest(["1.0.0", "1.10.0", "bogus"])         # Version("1.10.0")
latest([])                                   # None
```

`Version` is `total_ordering` and hashable; usable as a dict key / sort key.

## Version selection in the manager

- `load(name)` → highest available version.
- `load(name, version)` → exact version (raises `PluginNotFoundError` if absent).
- `load_all()` → highest version per plugin name.
- Only one version of a name can be loaded; loading a different version raises
  `PluginConflictError` (unload first).
- `manager.versions(name)` → available version strings, sorted.
- Dependency constraints (`>=`, `==`, etc.) are evaluated against available/loaded
  versions; unsatisfied constraints raise `PluginResolutionError` (or skip in
  `load_all`).