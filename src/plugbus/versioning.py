"""Version comparison for plugin versions.

Versions use a PEP 440-ish subset: dot-separated numeric components plus a
pre-release/post-release suffix (``1.2.0-alpha.1``) and a ``dev`` marker. Any
version string that cannot be parsed compares as unknown and sorts last.
"""

from __future__ import annotations

import re
from functools import total_ordering

_PATTERN = re.compile(
    r"^\s*v?(?P<release>\d+(?:\.\d+)*)"
    r"(?:(?:[-_.])(?P<pre>a|b|c|rc|alpha|beta|pre|preview)(?:[-_.]?(?P<pre_n>\d+))?)?"
    r"(?:(?:[-_.])(?P<post>post|rev|r)(?:[-_.]?(?P<post_n>\d+))?)?"
    r"(?:(?:[-_.])(?P<dev>dev)(?:[-_.]?(?P<dev_n>\d+))?)?\s*$",
    re.IGNORECASE,
)


def _key(value: str) -> tuple[int, ...] | None:
    match = _PATTERN.match(value)
    if not match:
        return None
    release = tuple(int(part) for part in match.group("release").split("."))
    # Pad releases so that 1.0 and 1.0.0 compare equal.
    width = 4
    release = release + (0,) * (width - len(release))

    pre = match.group("pre")
    if pre is None:
        pre_rank = 2  # final
        pre_num = 0
    else:
        pre = pre.lower()
        pre_rank = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}[pre]
        pre_num = int(match.group("pre_n") or 0)

    post = match.group("post")
    post_num = int(match.group("post_n") or 0) if post else 0

    dev = match.group("dev")
    dev_num = int(match.group("dev_n") or 0) if dev else 0

    # dev releases sort before the corresponding release.
    dev_rank = 1 if dev else 0
    return (release, dev_rank, pre_rank, pre_num, post_num, dev_num)


@total_ordering
class Version:
    """An immutable, comparable plugin version."""

    __slots__ = ("_raw", "_parsed")

    def __init__(self, raw: str) -> None:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError(f"Invalid version: {raw!r}")
        self._raw = raw.strip()
        self._parsed = _key(self._raw)

    @property
    def raw(self) -> str:
        return self._raw

    @property
    def parsed(self) -> tuple[int, ...] | None:
        return self._parsed

    @property
    def valid(self) -> bool:
        return self._parsed is not None

    def __str__(self) -> str:
        return self._raw

    def __repr__(self) -> str:
        return f"Version({self._raw!r})"

    def _cmp_key(self) -> tuple:
        if self._parsed is None:
            return ((0,),)
        return ((1,), self._parsed)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            other = Version(other)
        if not isinstance(other, Version):
            return NotImplemented
        return self._parsed is not None and other._parsed is not None and self._parsed == other._parsed

    def __lt__(self, other: object) -> bool:
        if isinstance(other, str):
            other = Version(other)
        if not isinstance(other, Version):
            return NotImplemented
        if self._parsed is None or other._parsed is None:
            # Unknown versions compare after known ones and are not equal to each other.
            if self._parsed is None and other._parsed is None:
                return self._raw < other._raw
            return self._parsed is None
        return self._parsed < other._parsed

    def __hash__(self) -> int:
        return hash(self._raw)


def compare_versions(a: str | Version, b: str | Version) -> int:
    """Return -1, 0 or 1 comparing two version strings/objects."""
    va, vb = a if isinstance(a, Version) else Version(a), b if isinstance(b, Version) else Version(b)
    if va == vb:
        return 0
    return -1 if va < vb else 1


def latest(versions: Iterable[str | Version]) -> Version | None:
    """Return the highest version in ``versions``, or ``None`` if empty."""
    items = [v if isinstance(v, Version) else Version(v) for v in versions]
    known = [v for v in items if v.valid]
    if not known:
        return None
    return max(known)