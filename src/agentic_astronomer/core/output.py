"""Where results are written, and how files are named.

Files go to ``<out_dir>/<archive>/``. ``out_dir`` defaults to ``$AGENTIC_ASTRONOMER_OUTPUT``
or ``./agentic-astronomer-data``. Names are deterministic: the same request gives the
same file name, e.g. ``euclid-dr1_cone_ra61.24000_dec-48.42000_3f9c1a2b7e.ecsv``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from astropy.coordinates import SkyCoord

from agentic_astronomer.core.cache import cache_key

OUTPUT_ENV_VAR = "AGENTIC_ASTRONOMER_OUTPUT"
DEFAULT_OUTPUT_DIR = "agentic-astronomer-data"


def output_dir(out_dir: str | Path | None = None) -> Path:
    """The base output directory (not created)."""
    if out_dir is not None:
        return Path(out_dir).expanduser()
    env = os.environ.get(OUTPUT_ENV_VAR)
    return Path(env).expanduser() if env else Path.cwd() / DEFAULT_OUTPUT_DIR


def output_path(
    archive: str,
    kind: str,
    params: Mapping[str, Any],
    suffix: str,
    *,
    coord: SkyCoord | None = None,
    out_dir: str | Path | None = None,
) -> Path:
    """Deterministic path for a result; parent directories are created."""
    key = cache_key(archive, {"kind": kind, **params})[:10]
    parts = [archive, kind]
    if coord is not None:
        icrs = coord.icrs
        parts.append(f"ra{icrs.ra.deg:.5f}_dec{icrs.dec.deg:+.5f}")
    parts.append(key)
    name = re.sub(r"[^A-Za-z0-9_.+\-]", "_", "_".join(parts)) + suffix
    path = output_dir(out_dir) / archive / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path
