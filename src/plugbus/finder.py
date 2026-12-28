"""Locate plugins across multiple directories/packages.

A plugin location may be:

* a directory containing plugin entries (``<name>.ini`` or
  ``<name>-<version>.ini``) or an installed Python package, or
* an installed Python module/package name importable from ``sys.path``.

Entries are discovered by parsing INI files that describe the plugin. See
``plugbus.plugin.PluginInfo`` for the supported keys.
"""

from __future__ import annotations

import configparser
import importlib
import importlib.util
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

from .plugin import PluginDependency, PluginInfo
from .versioning import Version

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    lowered = value.strip().lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise ValueError(f"Invalid boolean value: {value!r}")


@dataclass
class PluginLocation:
    """A directory or importable Python package that may contain plugins."""

    path: Path | None = None
    module: str | None = None
    name: str = ""

    def __post_init__(self) -> None:
        if self.path is not None and not self.path.exists():
            raise FileNotFoundError(f"Plugin location does not exist: {self.path}")
        if self.path is None and self.module is None:
            raise ValueError("PluginLocation needs either a path or a module")

    @classmethod
    def from_path(cls, path: os.PathLike[str] | str, name: str | None = None) -> "PluginLocation":
        p = Path(path).resolve()
        return cls(path=p, name=name or p.name)

    @classmethod
    def from_module(cls, module: str, name: str | None = None) -> "PluginLocation":
        return cls(module=module, name=name or module)


@dataclass
class DiscoveryResult:
    plugins: list[PluginInfo] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def add(self, info: PluginInfo) -> None:
        self.plugins.append(info)

    def extend(self, infos: Iterable[PluginInfo]) -> None:
        self.plugins.extend(infos)


class PluginFinder:
    """Find plugin metadata from multiple locations.

    Duplicate plugins (same name) across locations are reported via
    :meth:`PluginFinder.find_all` candidates; :meth:`PluginFinder.find`
    returns the most specific location last-wins order as configured.
    """

    def __init__(self, locations: Iterable[PluginLocation | os.PathLike[str] | str] = ()) -> None:
        self.locations: list[PluginLocation] = []
        for loc in locations:
            if isinstance(loc, (str, os.PathLike)):
                loc = PluginLocation.from_path(loc)
            if isinstance(loc, PluginLocation):
                self.locations.append(loc)
            else:
                raise TypeError(f"Invalid plugin location: {loc!r}")

    def add(self, location: PluginLocation | os.PathLike[str] | str) -> None:
        if isinstance(location, (str, os.PathLike)):
            location = PluginLocation.from_path(location)
        self.locations.append(location)

    # -- discovery ------------------------------------------------------
    def find_all(self) -> DiscoveryResult:
        result = DiscoveryResult()
        for loc in self.locations:
            try:
                result.extend(self._discover_location(loc))
            except Exception as exc:  # noqa: BLE001 - report per-location failures
                result.errors.append(f"{loc.name}: {exc}")
        return result

    def find(self) -> list[PluginInfo]:
        """Return unique plugins, later locations overriding earlier ones."""
        found = self.find_all()
        by_key: dict[tuple[str, str], PluginInfo] = {}
        for info in found.plugins:
            by_key[(info.name, info.version)] = info
        return list(by_key.values())

    def find_one(self, name: str, version: str | None = None) -> PluginInfo | None:
        for info in self.find():
            if info.name != name:
                continue
            if version is not None and info.version != version:
                continue
            return info
        return None

    def versions(self, name: str) -> list[PluginInfo]:
        return [info for info in self.find() if info.name == name]

    # -- internals ------------------------------------------------------
    def _discover_location(self, loc: PluginLocation) -> Iterator[PluginInfo]:
        if loc.module is not None:
            yield from self._discover_module(loc.module)
        elif loc.path is not None:
            if (loc.path / "__init__.py").exists():
                yield from self._discover_package(loc.path, loc.module or loc.path.name)
            else:
                yield from self._discover_dir(loc.path)

    def _discover_dir(self, directory: Path) -> Iterator[PluginInfo]:
        # Support both <name>.ini and <name>-<version>.ini so a directory can
        # hold multiple versions of the same plugin.
        import re

        version_suffix = re.compile(r"^(?P<name>.+?)-(?P<version>\d[^-]*)\.ini$")
        for entry in sorted(directory.iterdir()):
            if entry.suffix == ".ini":
                match = version_suffix.match(entry.name)
                info = self._parse_ini(entry, source=str(directory), filename_version=match.group("version") if match else None)
                if info is not None:
                    yield info
            elif entry.suffix == ".py" and entry.stem != "__init__":
                # A standalone module with no ini: default metadata. Skip if an
                # ini for the same plugin name already provides metadata.
                ini_for_stem = directory / f"{entry.stem}.ini"
                if ini_for_stem.exists():
                    continue
                yield PluginInfo(
                    name=entry.stem,
                    version="0.0.0",
                    entry_point=f"{entry.stem}:plugin",
                    source=str(directory),
                )
            elif entry.is_dir() and (entry / "__init__.py").exists():
                # A package in a directory: look for a package ini or default metadata.
                ini = entry / "plugin.ini"
                if ini.exists():
                    info = self._parse_ini(ini, source=str(directory))
                    if info is not None:
                        yield info
                else:
                    yield PluginInfo(
                        name=entry.name,
                        version="0.0.0",
                        entry_point=f"{entry.name}:plugin",
                        source=str(directory),
                    )

    def _discover_package(self, package_dir: Path, module_name: str) -> Iterator[PluginInfo]:
        ini = package_dir / "plugin.ini"
        if ini.exists():
            info = self._parse_ini(ini, source=str(package_dir))
            if info is not None:
                yield info
        else:
            # Fall back to importing the package and reading its metadata.
            yield PluginInfo(
                name=module_name,
                version="0.0.0",
                entry_point=f"{module_name}:plugin",
                source=str(package_dir),
            )

    def _discover_module(self, module_name: str) -> Iterator[PluginInfo]:
        try:
            spec = importlib.util.find_spec(module_name)
        except (ImportError, ValueError) as exc:
            raise ImportError(f"Cannot locate module {module_name!r}: {exc}") from exc
        if spec is None or spec.origin is None:
            return
        if spec.origin.endswith("__init__.py"):
            package_dir = Path(spec.origin).parent
            yield from self._discover_package(package_dir, module_name)
        else:
            module_path = Path(spec.origin).parent
            ini = module_path / f"{module_name}.ini"
            if ini.exists():
                info = self._parse_ini(ini, source=str(module_path))
                if info is not None:
                    yield info
            else:
                yield PluginInfo(
                    name=module_name,
                    version="0.0.0",
                    entry_point=module_name,
                    source=str(module_path),
                )

    def _parse_ini(
        self,
        path: Path,
        *,
        source: str | None = None,
        filename_version: str | None = None,
    ) -> PluginInfo | None:
        parser = configparser.ConfigParser(interpolation=None)
        try:
            with path.open(encoding="utf-8") as fh:
                parser.read_file(fh)
        except (configparser.Error, OSError) as exc:
            raise ValueError(f"Invalid plugin ini {path}: {exc}") from exc

        if not parser.has_section("plugin"):
            return None

        section = parser["plugin"]
        name = section.get("name", "").strip() or path.stem
        version = (filename_version or section.get("version", "0.0.0")).strip() or "0.0.0"
        Version(version)  # validate early

        entry_point = section.get("entry_point") or section.get("entry") or f"{name}:plugin"
        dependencies: list[PluginDependency] = []
        for raw in _split_multi(section.get("dependencies", "")):
            dependencies.append(_parse_dependency(raw))
        for raw in _split_multi(section.get("pip_dependencies", section.get("requirements", ""))):
            dependencies.append(PluginDependency(name=raw, kind="pip"))

        conflicts = [c.strip() for c in _split_multi(section.get("conflicts", "")) if c.strip()]
        capabilities = [c.strip().lower() for c in _split_multi(section.get("capabilities", "")) if c.strip()]

        enabled = _parse_bool(section.get("enabled", "true"), default=True)

        return PluginInfo(
            name=name,
            version=version,
            description=section.get("description", "").strip(),
            author=section.get("author", "").strip(),
            entry_point=entry_point,
            dependencies=dependencies,
            conflicts=conflicts,
            capabilities=capabilities,
            ini_path=str(path),
            source=source or str(path.parent),
            enabled_by_default=enabled,
        )


def _split_multi(value: str | None) -> list[str]:
    if not value:
        return []
    import re

    return [part.strip() for part in re.split(r"[,\n]", value) if part.strip()]


def _parse_dependency(raw: str) -> PluginDependency:
    raw = raw.strip()
    # Explicit pip marker: "pip:<name>[<constraint>]" denotes a Python package,
    # not a plugin. (preferred over the deprecated "pip_dependencies")
    if raw.lower().startswith("pip:"):
        rest = raw[4:].strip()
        if not rest:
            return PluginDependency(name=raw, kind="pip")
        # Parse the remainder as a dependency but mark it as a pip package.
        for op in (">=", "<=", "==", "!=", ">", "<", "~="):
            if op in rest:
                name, constraint = rest.split(op, 1)
                return PluginDependency(name=name.strip(), version=op + constraint.strip(), kind="pip")
        return PluginDependency(name=rest, kind="pip")
    # Forms: "name", "name>=1.0", "name!=1.2", "pkg==2.0"
    for op in (">=", "<=", "==", "!=", ">", "<", "~="):
        if op in raw:
            name, constraint = raw.split(op, 1)
            return PluginDependency(name=name.strip(), version=op + constraint.strip())
    return PluginDependency(name=raw)