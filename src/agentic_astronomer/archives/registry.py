"""Archive registry: ``register`` a backend class, look it up with ``get_archive``.

Built-in backends live in ``agentic_astronomer.archives.<module>`` and are listed in
``BUILTIN_MODULES``; they are imported lazily on first lookup so that importing the
package stays fast.
"""

from __future__ import annotations

import importlib
from typing import Any, TypeVar

from astropy.coordinates import SkyCoord

from agentic_astronomer.archives.base import Archive, Capability
from agentic_astronomer.core.coverage import CoverageCheck, CoverageStatus
from agentic_astronomer.core.errors import UnknownArchiveError

BUILTIN_MODULES: tuple[str, ...] = (
    "euclid",
    "gaia",
    "hips2fits",
    "legacysurvey",
    "mast",
    "panstarrs",
    "simbad",
    "vizier",
)
"""Modules under ``agentic_astronomer.archives`` that register built-in backends."""

_classes: dict[str, type[Archive]] = {}
_instances: dict[str, Archive] = {}
_builtins_loaded = False

A = TypeVar("A", bound=type[Archive])


def register(cls: A) -> A:
    """Class decorator: add an ``Archive`` subclass to the registry under ``cls.name``."""
    name = getattr(cls, "name", None)
    if not isinstance(name, str) or not name or name != name.lower():
        raise ValueError(f"{cls.__name__}.name must be a non-empty lowercase string")
    existing = _classes.get(name)
    if existing is not None and existing is not cls:
        raise ValueError(f"Archive name '{name}' is already registered by {existing.__qualname__}")
    _classes[name] = cls
    _instances.pop(name, None)
    return cls


def unregister(name: str) -> None:
    """Remove an archive (mainly for tests)."""
    _classes.pop(name, None)
    _instances.pop(name, None)


def _load_builtins() -> None:
    global _builtins_loaded
    if _builtins_loaded:
        return
    for module in BUILTIN_MODULES:
        importlib.import_module(f"agentic_astronomer.archives.{module}")
    _builtins_loaded = True


def archive_names() -> list[str]:
    _load_builtins()
    return sorted(_classes)


def get_archive(name: str) -> Archive:
    """The (shared) instance of the archive called ``name`` (case-insensitive)."""
    _load_builtins()
    key = name.strip().lower()
    if key not in _classes:
        known = ", ".join(sorted(_classes)) or "none registered yet"
        raise UnknownArchiveError(f"Unknown archive '{name}'. Available archives: {known}.")
    if key not in _instances:
        _instances[key] = _classes[key]()
    return _instances[key]


def list_archives(capability: Capability | str | None = None) -> list[dict[str, Any]]:
    """Descriptions of all registered archives, optionally only those with ``capability``."""
    _load_builtins()
    wanted = Capability(capability) if capability is not None else None
    archives = (get_archive(n) for n in sorted(_classes))
    return [a.describe() for a in archives if wanted is None or a.supports(wanted)]


_STATUS_ORDER = {
    CoverageStatus.INSIDE: 0,
    CoverageStatus.PARTIAL: 1,
    CoverageStatus.UNKNOWN: 2,
    CoverageStatus.OUTSIDE: 3,
}


def check_coverage_all(
    coord: SkyCoord,
    radius_arcsec: float = 0.0,
    *,
    capability: Capability | str | None = None,
    include_outside: bool = True,
) -> list[CoverageCheck]:
    """Coverage of ``coord`` in every registered archive, best matches first.

    Order: inside, partial, unknown (no fixed footprint), outside. Pass
    ``include_outside=False`` to keep only archives that may have data there.
    """
    _load_builtins()
    wanted = Capability(capability) if capability is not None else None
    checks = [
        archive.check_coverage(coord, radius_arcsec)
        for archive in (get_archive(n) for n in sorted(_classes))
        if wanted is None or archive.supports(wanted)
    ]
    if not include_outside:
        checks = [c for c in checks if c.status is not CoverageStatus.OUTSIDE]
    return sorted(checks, key=lambda c: (_STATUS_ORDER[c.status], c.archive or ""))
