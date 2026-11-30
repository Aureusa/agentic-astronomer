"""On-disk cache keyed by a hash of (archive, parameters).

Layout: ``<root>/<archive>/<key[:2]>/<key><suffix>``. The root is
``$AGENTIC_ASTRONOMER_CACHE`` if set, otherwise ``~/.cache/agentic-astronomer``.
Writes are atomic (write to a temporary file, then rename), so a crashed download
never leaves a half-written file that looks like a cache hit.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

CACHE_ENV_VAR = "AGENTIC_ASTRONOMER_CACHE"
DEFAULT_CACHE_DIR = Path("~/.cache/agentic-astronomer")


def default_cache_dir() -> Path:
    """The cache root from ``$AGENTIC_ASTRONOMER_CACHE``, or the default location."""
    env = os.environ.get(CACHE_ENV_VAR)
    return Path(env).expanduser() if env else DEFAULT_CACHE_DIR.expanduser()


def _json_default(obj: Any) -> Any:
    """Make common astro objects hashable in a stable, unit-explicit way."""
    if isinstance(obj, SkyCoord):
        icrs = obj.icrs
        return {"ra_deg": round(float(icrs.ra.deg), 9), "dec_deg": round(float(icrs.dec.deg), 9)}
    if isinstance(obj, u.Quantity):
        return {"value": obj.value.tolist(), "unit": obj.unit.to_string()}
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(obj, key=repr)
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"cannot hash parameter of type {type(obj).__name__}: {obj!r}")


def cache_key(archive: str, params: Mapping[str, Any]) -> str:
    """Stable SHA-256 hex digest of the archive name and its parameters.

    Key order does not matter; values must be JSON-serialisable or one of
    SkyCoord, Quantity, Path, set, numpy scalar/array.
    """
    payload = json.dumps(
        {"archive": archive.lower(), "params": dict(params)},
        sort_keys=True,
        default=_json_default,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _safe_name(archive: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_" else "_" for c in archive.lower())
    return cleaned or "_"


class Cache:
    """Content cache for downloaded files and small JSON results."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root).expanduser() if root is not None else default_cache_dir()

    def path_for(self, archive: str, params: Mapping[str, Any], suffix: str = "") -> Path:
        """Where the entry for these parameters lives (whether or not it exists)."""
        key = cache_key(archive, params)
        return self.root / _safe_name(archive) / key[:2] / f"{key}{suffix}"

    def get(self, archive: str, params: Mapping[str, Any], suffix: str = "") -> Path | None:
        """Path of the cached file, or ``None`` on a miss."""
        path = self.path_for(archive, params, suffix)
        return path if path.is_file() else None

    def put(
        self,
        archive: str,
        params: Mapping[str, Any],
        source: str | Path,
        suffix: str = "",
        *,
        move: bool = False,
    ) -> Path:
        """Copy (or move) ``source`` into the cache atomically; return the cached path."""
        dest = self.path_for(archive, params, suffix)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".tmp-")
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            if move:
                shutil.move(str(source), tmp)
            else:
                shutil.copyfile(source, tmp)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    def get_json(self, archive: str, params: Mapping[str, Any]) -> Any | None:
        """Cached JSON value, or ``None`` on a miss or an unreadable entry."""
        path = self.get(archive, params, ".json")
        if path is None:
            return None
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def put_json(self, archive: str, params: Mapping[str, Any], value: Any) -> Path:
        """Store a JSON-serialisable value atomically."""
        dest = self.path_for(archive, params, ".json")
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(value, fh, default=_json_default)
            os.replace(tmp_name, dest)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        return dest

    def clear(self, archive: str | None = None) -> None:
        """Delete the whole cache, or only one archive's entries."""
        target = self.root / _safe_name(archive) if archive else self.root
        if target.exists():
            shutil.rmtree(target)
