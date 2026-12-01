"""Read a list of sources (positions or names) from a file, a URL, or a table we wrote.

Accepted inputs:

- a plain text file, one source per line: ``10.68 41.27``, ``00:42:44.3 +41:16:09``,
  ``gal 121.17 -21.57``, ``M31``, or ``<id> <ra> <dec>``; ``#`` starts a comment;
- any table astropy can read (CSV, ECSV, FITS, VOTable, ...), including the tables
  written by ``cone_search`` / ``run_query`` (``.ecsv``);
- an ``http(s)://`` URL to either of the above (downloaded and cached).

RA/Dec columns are detected by name (``ra``/``dec``, ``RA_ICRS``/``DE_ICRS``,
``right_ascension``/``declination``, ``RAJ2000``/``DEJ2000``, ``s_ra``/``s_dec``, ...), or
given explicitly. Without coordinates, a name column is resolved (SIMBAD, then NED).
Bad rows are skipped and reported, not fatal.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.core.cache import Cache
from agentic_astronomer.core.coords import parse_target
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.resolve import ResolvedObject, resolve_name

MAX_DOWNLOAD_MB = 200.0
TABLE_SUFFIXES = (
    ".csv",
    ".ecsv",
    ".fits",
    ".fit",
    ".fits.gz",
    ".fz",
    ".vot",
    ".votable",
    ".xml",
    ".tsv",
    ".hdf5",
    ".h5",
    ".parquet",
)

RA_NAMES = (
    "ra",
    "ra_deg",
    "radeg",
    "ra_icrs",
    "raj2000",
    "_raj2000",
    "ra_j2000",
    "ra2000",
    "right_ascension",
    "s_ra",
    "alpha",
    "ramean",
    "ra_obj",
    "target_ra",
)
DEC_NAMES = (
    "dec",
    "dec_deg",
    "decdeg",
    "de_icrs",
    "dej2000",
    "_dej2000",
    "dec_j2000",
    "de2000",
    "declination",
    "s_dec",
    "delta",
    "decmean",
    "dec_obj",
    "de",
    "target_dec",
)
GLON_NAMES = ("glon", "l", "gal_l", "lii")
GLAT_NAMES = ("glat", "b", "gal_b", "bii")
ID_NAMES = (
    "id",
    "object_id",
    "source_id",
    "objid",
    "obj_id",
    "objectid",
    "source",
    "designation",
    "main_id",
    "name",
    "target_name",
    "target",
    "object",
    "obs_id",
)
NAME_NAMES = ("name", "object", "target", "target_name", "main_id", "designation", "objname")


@dataclass
class SourceList:
    """Sources with ICRS positions; ``table`` has columns id, ra_deg, dec_deg."""

    table: Table
    origin: str
    detected: dict[str, str | None] = field(default_factory=dict)
    skipped: list[tuple[int, str]] = field(default_factory=list)
    n_resolved: int = 0

    def __len__(self) -> int:
        return len(self.table)

    def coords(self) -> SkyCoord:
        return SkyCoord(self.table["ra_deg"] * u.deg, self.table["dec_deg"] * u.deg)

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "origin": self.origin,
            "n_sources": len(self.table),
            "detected_columns": self.detected,
            "n_skipped": len(self.skipped),
        }
        if self.n_resolved:
            out["n_resolved_by_name"] = self.n_resolved
        if self.skipped:
            out["skipped_examples"] = [f"row {i}: {why}" for i, why in self.skipped[:5]]
        if len(self.table):
            out["first"] = {k: _plain(self.table[0][k]) for k in self.table.colnames}
        return out


def _plain(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    return value


def _find(colnames: Sequence[str], candidates: Sequence[str]) -> str | None:
    lower = {c.lower(): c for c in colnames}
    for cand in candidates:
        if cand in lower:
            return lower[cand]
    return None


def _fetch(url: str, cache: Cache | None) -> Path:
    import requests

    cache = cache or Cache()
    key = {"url": url}
    suffix = next((s for s in TABLE_SUFFIXES if url.lower().split("?")[0].endswith(s)), ".dat")
    hit = cache.get("sources", key, suffix)
    if hit is not None:
        return hit
    try:
        with requests.get(url, stream=True, timeout=60) as response:
            response.raise_for_status()
            size = int(response.headers.get("content-length") or 0)
            if size > MAX_DOWNLOAD_MB * 1e6:
                raise InvalidQueryError(
                    f"{url} is {size / 1e6:.0f} MB, more than {MAX_DOWNLOAD_MB:g} MB. "
                    "Download it yourself and pass the local file."
                )
            tmp = cache.path_for("sources", key, suffix + ".part")
            tmp.parent.mkdir(parents=True, exist_ok=True)
            total = 0
            with open(tmp, "wb") as fh:
                for chunk in response.iter_content(1 << 20):
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_MB * 1e6:
                        raise InvalidQueryError(
                            f"{url} is larger than {MAX_DOWNLOAD_MB:g} MB; download it yourself."
                        )
                    fh.write(chunk)
    except AgenticAstronomerError:
        raise
    except Exception as exc:
        raise ArchiveUnavailableError(
            f"Could not download {url} ({type(exc).__name__}: {short_message(exc)})."
        ) from exc
    return cache.put("sources", key, tmp, suffix, move=True)


def _read_table(path: Path) -> Table | None:
    """Read ``path`` as a table, or None if it is not one astropy recognises."""
    try:
        return Table.read(path)
    except Exception:
        pass
    try:
        from astropy.io import ascii

        table = ascii.read(path, guess=True)
        return table if len(table.colnames) >= 2 else None
    except Exception:
        return None


def _column_values(table: Table, name: str, is_ra: bool) -> np.ndarray[Any, Any]:
    """Degrees as floats (NaN where missing); handles units and sexagesimal strings."""
    col = table[name]
    if col.dtype.kind in "USO":
        unit = u.hourangle if is_ra else u.deg
        out = np.full(len(col), np.nan)
        for i, value in enumerate(col):
            text = str(value).strip()
            if not text or text in ("--", "nan"):
                continue
            try:
                out[i] = float(text)
            except ValueError:
                try:
                    angle = (
                        SkyCoord(f"{text} 0", unit=(unit, u.deg)).ra.deg
                        if is_ra
                        else SkyCoord(f"0 {text}", unit=(u.deg, unit)).dec.deg
                    )
                    out[i] = float(angle)
                except Exception:
                    pass
        return out
    values = np.ma.filled(np.ma.asarray(col, dtype=float), np.nan)
    if col.unit is not None:
        with contextlib.suppress(u.UnitConversionError):
            values = (values * col.unit).to_value(u.deg)
    return np.asarray(values, dtype=float)


def _from_table(
    table: Table,
    origin: str,
    *,
    ra_col: str | None,
    dec_col: str | None,
    id_col: str | None,
    name_col: str | None,
    resolver: Callable[[str], ResolvedObject],
    resolve_names: bool,
) -> SourceList:
    names = table.colnames
    for given in (ra_col, dec_col, id_col, name_col):
        if given is not None and given not in names:
            raise InvalidQueryError(f"Column {given!r} not found. Columns: {', '.join(names[:40])}")
    if ra_col is None and dec_col is None:
        ra_col, dec_col = _best_pair(table)
    ra_col = ra_col or _find(names, RA_NAMES)
    dec_col = dec_col or _find(names, DEC_NAMES)
    frame = "icrs"
    if not (ra_col and dec_col):
        glon, glat = _find(names, GLON_NAMES), _find(names, GLAT_NAMES)
        if glon and glat and not (ra_col or dec_col):
            ra_col, dec_col, frame = glon, glat, "galactic"
    if bool(ra_col) != bool(dec_col):
        # Half a coordinate pair: never fall back to resolving names (it would send every
        # row's ID to SIMBAD); ask for the missing column instead.
        found, missing = ("RA", "Dec") if ra_col else ("Dec", "RA")
        raise InvalidQueryError(
            f"Found a {found} column ({ra_col or dec_col!r}) but no {missing} column. "
            f"Columns: {', '.join(names[:40])}. Pass ra_col and dec_col explicitly."
        )
    id_col = id_col or _find([n for n in names if n not in (ra_col, dec_col)], ID_NAMES)
    detected: dict[str, str | None] = {"ra": ra_col, "dec": dec_col, "id": id_col, "frame": frame}
    others = [
        f"{r}/{d}"
        for r, d in PAIRS
        if r in {n.lower() for n in names}
        and d in {n.lower() for n in names}
        and r != (ra_col or "").lower()
    ]
    if others:
        detected["other_coordinate_columns"] = ", ".join(others)

    ids = [str(v) for v in table[id_col]] if id_col else [str(i) for i in range(len(table))]
    skipped: list[tuple[int, str]] = []
    rows: list[tuple[str, float, float, str]] = []
    n_resolved = 0

    if ra_col and dec_col:
        ra = _column_values(table, ra_col, is_ra=frame == "icrs")
        dec = _column_values(table, dec_col, is_ra=False)
        good = np.isfinite(ra) & np.isfinite(dec) & (np.abs(dec) <= 90)
        for bad in np.flatnonzero(~good):
            skipped.append((int(bad), f"invalid coordinates ({ra[bad]}, {dec[bad]})"))
        if frame == "galactic":
            icrs = SkyCoord(ra[good] * u.deg, dec[good] * u.deg, frame="galactic").icrs
            ra[good], dec[good] = icrs.ra.deg, icrs.dec.deg
        rows = [(ids[i], float(ra[i]), float(dec[i]), "") for i in np.flatnonzero(good)]
    else:
        name_col = name_col or _find(names, NAME_NAMES)
        if not name_col or not resolve_names:
            raise InvalidQueryError(
                "No RA/Dec columns found and no name column to resolve. Columns: "
                f"{', '.join(names[:40])}. Pass ra_col/dec_col (or name_col) explicitly."
            )
        detected["name"] = name_col
        for i, value in enumerate(table[name_col]):
            text = str(value).strip()
            try:
                obj = resolver(text)
            except AgenticAstronomerError as exc:
                skipped.append((int(i), short_message(exc, 120)))
                continue
            rows.append((ids[i], obj.ra_deg, obj.dec_deg, obj.name))
            n_resolved += 1
    return SourceList(_rows_table(rows), origin, detected, skipped, n_resolved)


PAIRS = (
    ("ra", "dec"),
    ("right_ascension", "declination"),
    ("ra_icrs", "de_icrs"),
    ("raj2000", "dej2000"),
    ("_raj2000", "_dej2000"),
    ("ra_deg", "dec_deg"),
    ("radeg", "decdeg"),
    ("s_ra", "s_dec"),
    ("alpha", "delta"),
    ("target_ra", "target_dec"),
)


def _best_pair(table: Table) -> tuple[str | None, str | None]:
    """When several RA/Dec pairs exist, the one with the most distinct positions.

    Catalogues sometimes carry a second pair that is not the object position (e.g. the
    Euclid Q1 morphology catalogue's ``ra``/``dec`` are tile centres, while
    ``right_ascension``/``declination`` are the galaxies).
    """
    lower = {c.lower(): c for c in table.colnames}
    present = [(lower[r], lower[d]) for r, d in PAIRS if r in lower and d in lower]
    if len(present) < 2:
        return (None, None)
    sample = table[: min(len(table), 5000)]

    def distinct(pair: tuple[str, str]) -> int:
        try:
            ra = np.round(np.asarray(sample[pair[0]], float), 6)
            dec = np.round(np.asarray(sample[pair[1]], float), 6)
        except (TypeError, ValueError):
            return 0
        return len(set(zip(ra.tolist(), dec.tolist(), strict=True)))

    return max(present, key=distinct)


_ID_RA_DEC = re.compile(
    r"^(?P<id>.+?)[\s,]+(?P<ra>[-+]?[\d.]+(?:[eE][-+]?\d+)?)[\s,]+"
    r"(?P<dec>[-+]?[\d.]+(?:[eE][-+]?\d+)?)$"
)


def _from_lines(
    lines: Sequence[str], origin: str, *, resolver: Callable[[str], ResolvedObject]
) -> SourceList:
    rows: list[tuple[str, float, float, str]] = []
    skipped: list[tuple[int, str]] = []
    n_resolved = 0
    for lineno, raw in enumerate(lines, start=1):
        text = raw.split("#", 1)[0].strip()
        if not text:
            continue
        ident = str(lineno)
        match = _ID_RA_DEC.match(text)
        try:
            if match and not all(_is_number(t) for t in re.split(r"[\s,]+", match.group("id"))):
                ident = match.group("id").strip()
                parsed = parse_target((float(match.group("ra")), float(match.group("dec"))))
            else:
                parsed = parse_target(text, resolver=resolver)
        except AgenticAstronomerError as exc:
            skipped.append((lineno, short_message(exc, 120)))
            continue
        name = ""
        if parsed.resolved is not None:
            n_resolved += 1
            name = parsed.resolved.name
            ident = text
        rows.append((ident, float(parsed.coord.ra.deg), float(parsed.coord.dec.deg), name))
    detected: dict[str, str | None] = {"format": "one source per line"}
    return SourceList(_rows_table(rows), origin, detected, skipped, n_resolved)


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def _rows_table(rows: Sequence[tuple[str, float, float, str]]) -> Table:
    table = Table(
        {
            "id": [r[0] for r in rows],
            "ra_deg": np.array([r[1] for r in rows], dtype=float),
            "dec_deg": np.array([r[2] for r in rows], dtype=float),
        }
    )
    if any(r[3] for r in rows):
        table["resolved_name"] = [r[3] for r in rows]
    return table


def read_sources(
    source: str | Path,
    *,
    ra_col: str | None = None,
    dec_col: str | None = None,
    id_col: str | None = None,
    name_col: str | None = None,
    resolve_names: bool = True,
    resolver: Callable[[str], ResolvedObject] = resolve_name,
    cache: Cache | None = None,
) -> SourceList:
    """Read sources from a file path or URL (see module docstring)."""
    origin = str(source)
    if origin.startswith(("http://", "https://")):
        path = _fetch(origin, cache)
    else:
        path = Path(origin).expanduser()
        if not path.is_file():
            raise InvalidQueryError(f"Source list {origin!r} not found.")

    explicit = any(c is not None for c in (ra_col, dec_col, id_col, name_col))
    is_table_suffix = path.name.lower().endswith(TABLE_SUFFIXES)
    table = _read_table(path) if (is_table_suffix or explicit) else None
    if table is None and not is_table_suffix:
        # Text: a table with a recognisable header, or one source per line.
        candidate = _read_table(path)
        if candidate is not None and (
            explicit
            or (_find(candidate.colnames, RA_NAMES) and _find(candidate.colnames, DEC_NAMES))
            or _find(candidate.colnames, NAME_NAMES)
        ):
            table = candidate
    if table is not None:
        return _from_table(
            table,
            origin,
            ra_col=ra_col,
            dec_col=dec_col,
            id_col=id_col,
            name_col=name_col,
            resolver=resolver,
            resolve_names=resolve_names,
        )
    if is_table_suffix:
        raise InvalidQueryError(f"Could not read {origin!r} as a table.")
    lines = path.read_text(errors="replace").splitlines()
    result = _from_lines(lines, origin, resolver=resolver)
    if not len(result) and not result.skipped:
        raise InvalidQueryError(f"No sources found in {origin!r}.")
    return result


def safe_filename(text: str, max_len: int = 80) -> str:
    """A file-name-safe version of a source ID."""
    cleaned = re.sub(r"[^A-Za-z0-9_.+\-]+", "_", text.strip()).strip("._")
    if cleaned.startswith("-"):  # e.g. negative Euclid object IDs; "-x" reads as a CLI option
        cleaned = "m" + cleaned[1:]
    return (cleaned or "source")[:max_len]
