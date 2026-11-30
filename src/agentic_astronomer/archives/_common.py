"""Helpers shared by archive backends: ADQL limits, saving results, health checks."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.output import output_path
from agentic_astronomer.core.provenance import Provenance, write_provenance
from agentic_astronomer.core.results import ImageResult, TableResult

if TYPE_CHECKING:
    from agentic_astronomer.archives.base import Archive, ArchiveStatus

_SELECT_HEAD = re.compile(r"^\s*SELECT\s+((?:DISTINCT|ALL)\s+)?(?:TOP\s+(\d+)\s+)?", re.I)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

MAX_CONE_RADIUS_ARCSEC = 3600.0
"""Largest cone search radius accepted by default (1 degree)."""


def limit_adql(adql: str, max_rows: int) -> str:
    """Make ``adql`` return at most ``max_rows + 1`` rows (the extra row detects truncation).

    Adds ``TOP max_rows+1`` after ``SELECT [DISTINCT]``, or lowers an existing larger TOP.
    A smaller TOP set by the caller is kept. Queries not starting with SELECT are left
    alone; callers also pass ``maxrec`` to the service.
    """
    if max_rows < 1:
        raise ValueError(f"max_rows must be >= 1, got {max_rows}")
    adql = adql.strip().rstrip(";").strip()
    match = _SELECT_HEAD.match(adql)
    if not match:
        return adql
    top = match.group(2)
    if top is not None and int(top) <= max_rows:
        return adql
    head = f"SELECT {match.group(1) or ''}TOP {max_rows + 1} "
    return head + adql[match.end() :]


def validate_columns(columns: Iterable[str]) -> list[str]:
    """Column names must be plain identifiers (no expressions, no injection)."""
    cols = list(columns)
    bad = [c for c in cols if not _IDENTIFIER.match(c)]
    if bad:
        raise InvalidQueryError(
            f"Invalid column name(s) {bad}: use plain column names. "
            "For expressions, write an ADQL query instead."
        )
    return cols


def validate_radius(radius_arcsec: float, maximum: float = MAX_CONE_RADIUS_ARCSEC) -> float:
    if not 0 < radius_arcsec <= maximum:
        raise InvalidQueryError(
            f"radius_arcsec must be > 0 and <= {maximum:g}, got {radius_arcsec:g}. "
            "For larger areas, write an ADQL query or split the search."
        )
    return float(radius_arcsec)


def cone_adql(
    table: str,
    ra_col: str,
    dec_col: str,
    columns: Sequence[str],
    coord: SkyCoord,
    radius_arcsec: float,
) -> str:
    """ADQL cone search, nearest first, with a ``dist_arcsec`` column."""
    icrs = coord.icrs
    ra, dec, r = float(icrs.ra.deg), float(icrs.dec.deg), radius_arcsec / 3600.0
    point = f"POINT('ICRS', {ra_col}, {dec_col})"
    centre = f"POINT('ICRS', {ra!r}, {dec!r})"
    cols = ", ".join(columns) if columns else "*"
    return (
        f"SELECT {cols}, DISTANCE({point}, {centre}) * 3600 AS dist_arcsec "
        f"FROM {table} "
        f"WHERE 1 = CONTAINS({point}, CIRCLE('ICRS', {ra!r}, {dec!r}, {r!r})) "
        f"ORDER BY dist_arcsec"
    )


def save_table(
    archive: Archive,
    table: Table,
    *,
    kind: str,
    params: Mapping[str, Any],
    query: str | dict[str, Any],
    max_rows: int,
    coord: SkyCoord | None = None,
    out_dir: str | Path | None = None,
    service_url: str | None = None,
    release: str | None = None,
    notes: Sequence[str] = (),
) -> TableResult:
    """Write the table (capped at ``max_rows``) and its provenance sidecar."""
    path = output_path(archive.name, kind, params, ".ecsv", coord=coord, out_dir=out_dir)
    result = TableResult.from_table(table, path, max_rows=max_rows, archive=archive.name)
    prov = Provenance(
        archive=archive.name,
        query=query,
        service_url=service_url,
        release=release,
        citation=archive.citation(),
        extra={"kind": kind, "params": dict(params), "truncated": result.truncated},
    )
    if notes:
        prov.extra["notes"] = list(notes)
    return replace(result, provenance_path=write_provenance(path, prov), notes=tuple(notes))


def finish_image(
    archive: Archive,
    path: Path,
    *,
    band: str | None,
    query: str | dict[str, Any],
    service_url: str | None = None,
    release: str | None = None,
    notes: Sequence[str] = (),
    extra: Mapping[str, Any] | None = None,
    expected: tuple[SkyCoord, float] | None = None,
) -> ImageResult:
    """Summarise a downloaded FITS image and write its provenance sidecar.

    ``expected`` = (position, size in arcsec) of the request: the image must actually be
    of that position (see ``check_centre``); otherwise the file is deleted and an error
    raised, so a wrong cutout is never kept.
    """
    result = ImageResult.from_fits(path, band=band, archive=archive.name)
    if expected is not None:
        try:
            check_centre(result, *expected)
        except ArchiveUnavailableError:
            path.unlink(missing_ok=True)
            raise
    prov = Provenance(
        archive=archive.name,
        query=query,
        service_url=service_url,
        release=release,
        citation=archive.citation(),
        extra=dict(extra or {}),
    )
    if notes:
        prov.extra["notes"] = list(notes)
    return replace(result, provenance_path=write_provenance(path, prov), notes=tuple(notes))


def check_centre(result: ImageResult, coord: SkyCoord, size_arcsec: float) -> None:
    """Raise if the image is not of the requested position.

    A full-size cutout must be centred within max(1", 1.5 px); a truncated one (at an image
    edge) must still contain the position. Catches mixed-up responses, which happened with
    a client shared between threads.
    """
    if result.wcs_center is None or not result.pixel_scale_arcsec:
        return
    scale = result.pixel_scale_arcsec
    full = all(n * scale >= 0.9 * size_arcsec for n in result.shape[-2:])
    tolerance = max(1.0, 1.5 * scale) if full else 0.75 * size_arcsec
    centre = SkyCoord(result.wcs_center[0] * u.deg, result.wcs_center[1] * u.deg)
    offset = float(centre.separation(coord.icrs).arcsec)
    if offset > tolerance:
        raise ArchiveUnavailableError(
            f"The returned cutout is centred {offset:.1f} arcsec from the requested position "
            f"(tolerance {tolerance:.1f}); it was discarded as a mixed-up or wrong response. "
            "Retry the request."
        )


_AVAILABLE = re.compile(r"<(?:\w+:)?available>\s*(true|false)\s*</", re.I)
_NOTE = re.compile(r"<(?:\w+:)?note>(.*?)</(?:\w+:)?note>", re.I | re.S)


def _visible_text(page: str, limit: int = 200) -> str:
    page = re.sub(r"<(script|style|svg)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 3] + "..."


def vosi_available(service_url: str, *, timeout: float = 15.0) -> tuple[bool, str]:
    """Check ``<service_url>/availability`` (IVOA VOSI). Returns (available, message).

    Does not trust the HTTP status alone: some archives answer maintenance with an
    HTML page and status 200.
    """
    url = service_url.rstrip("/") + "/availability"
    try:
        response = requests.get(url, timeout=timeout)
    except requests.RequestException as exc:
        return False, f"{url} unreachable ({type(exc).__name__}: {short_message(exc)})"
    body = response.text
    match = _AVAILABLE.search(body)
    if match:
        available = match.group(1).lower() == "true"
        note = _NOTE.search(body)
        message = html.unescape(note.group(1)).strip() if note else ""
        if message.lower() in {"null", "none"}:  # some services put a literal "null" here
            message = ""
        return available, message or ("available" if available else "service reports unavailable")
    if not response.ok:
        return False, f"{url} returned HTTP {response.status_code}"
    return False, (
        f"{url} returned a web page instead of a VOSI availability document "
        f"(likely maintenance): '{_visible_text(body)}'"
    )


def status_from_endpoints(
    archive: Archive, endpoints: Sequence[tuple[str, str]], *, timeout: float = 15.0
) -> ArchiveStatus:
    """Combine VOSI checks of (label, url) endpoints into one ArchiveStatus."""
    from agentic_astronomer.archives.base import ArchiveStatus

    details: dict[str, Any] = {}
    for label, url in endpoints:
        ok, message = vosi_available(url, timeout=timeout)
        details[label] = {"url": url, "available": ok, "message": message}
    up = [label for label, d in details.items() if d["available"]]
    if not up:
        message = "No endpoint is available; try again later."
    elif len(up) == len(details):
        message = "available"
    else:
        down = [label for label in details if label not in up]
        message = f"Available via {', '.join(up)}; {', '.join(down)} down."
    return ArchiveStatus(archive.name, bool(up), message, details=details)
