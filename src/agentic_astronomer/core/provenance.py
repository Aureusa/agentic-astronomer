"""Provenance sidecars: ``<file>.provenance.json`` next to every file we write.

A sidecar records enough to reproduce the file and to cite the archive: the archive,
service URL, data release, the exact query or parameters, when it ran, the software
versions, and the archive's citation / acknowledgement text.
"""

from __future__ import annotations

import json
import platform
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

SIDECAR_SUFFIX = ".provenance.json"
SCHEMA_VERSION = 1

_TRACKED_PACKAGES = ("agentic-astronomer", "astroquery", "astropy", "pyvo", "numpy")


def software_versions() -> dict[str, str]:
    """Installed versions of the packages that affect results (read from metadata)."""
    versions = {"python": platform.python_version()}
    for name in _TRACKED_PACKAGES:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "not installed"
    return versions


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class Provenance:
    """Where a file came from and how to cite it."""

    archive: str
    query: str | dict[str, Any]
    """The exact ADQL / query string, or the parameters of the request."""
    service_url: str | None = None
    release: str | None = None
    """Archive environment or data release, e.g. 'Euclid Q1' or 'Gaia DR3'."""
    citation: str | None = None
    retrieved_utc: str = field(default_factory=_utc_now)
    software: dict[str, str] = field(default_factory=software_versions)
    extra: dict[str, Any] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Provenance:
        known = {f for f in cls.__dataclass_fields__}
        unknown = {k: v for k, v in data.items() if k not in known}
        kwargs = {k: v for k, v in data.items() if k in known}
        prov = cls(**kwargs)
        prov.extra.update(unknown)  # keep fields written by newer versions
        return prov


def sidecar_path(data_path: str | Path) -> Path:
    """``image.fits`` -> ``image.fits.provenance.json`` (same directory)."""
    data_path = Path(data_path)
    return data_path.with_name(data_path.name + SIDECAR_SUFFIX)


def write_provenance(data_path: str | Path, provenance: Provenance) -> Path:
    """Write the sidecar for ``data_path`` and return its path."""
    path = sidecar_path(data_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(provenance.to_dict(), indent=2, default=str) + "\n")
    return path


def read_provenance(data_path: str | Path) -> Provenance:
    """Read the sidecar for ``data_path`` (pass the data file, not the sidecar)."""
    path = Path(data_path)
    if not path.name.endswith(SIDECAR_SUFFIX):
        path = sidecar_path(path)
    return Provenance.from_dict(json.loads(path.read_text()))
