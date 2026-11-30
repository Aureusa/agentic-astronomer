"""Object name resolution: SIMBAD first, NED as fallback, results cached on disk."""

from __future__ import annotations

import re
import warnings
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.core.cache import Cache
from agentic_astronomer.core.errors import NameResolutionError, short_message


@dataclass(frozen=True)
class ResolvedObject:
    """An object name resolved to ICRS coordinates."""

    query: str
    """The name as given."""
    name: str
    """The resolver's main identifier, e.g. 'M  31' from SIMBAD."""
    ra_deg: float
    dec_deg: float
    source: str
    """Which service resolved it: 'SIMBAD' or 'NED'."""
    object_type: str | None = None

    @property
    def coord(self) -> SkyCoord:
        return SkyCoord(self.ra_deg * u.deg, self.dec_deg * u.deg, frame="icrs")

    def summary(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "name": self.name,
            "ra_deg": round(self.ra_deg, 7),
            "dec_deg": round(self.dec_deg, 7),
            "object_type": self.object_type,
            "resolved_by": self.source,
        }


Lookup = Callable[[str], ResolvedObject | None]
"""A lookup returns ``None`` when the name is unknown and raises on service errors."""


def _clean(value: Any) -> str | None:
    if value is None or np.ma.is_masked(value):
        return None
    text = value.decode() if isinstance(value, bytes) else str(value)
    return text.strip() or None


def _finite(value: Any) -> float | None:
    if value is None or np.ma.is_masked(value):
        return None
    number = float(value)
    return number if np.isfinite(number) else None


def simbad_lookup(name: str) -> ResolvedObject | None:
    """Resolve with SIMBAD (astroquery >= 0.4.8 TAP interface; ra/dec in degrees)."""
    from astroquery.simbad import Simbad

    simbad = Simbad()
    simbad.add_votable_fields("otype")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # astroquery warns on no match
        table = simbad.query_object(name)
    if table is None or len(table) == 0:
        return None
    row = table[0]
    ra, dec = _finite(row["ra"]), _finite(row["dec"])
    if ra is None or dec is None:
        return None
    otype = _clean(row["otype"]) if "otype" in table.colnames else None
    return ResolvedObject(name, _clean(row["main_id"]) or name, ra, dec, "SIMBAD", otype)


def ned_lookup(name: str) -> ResolvedObject | None:
    """Resolve with NED (RA/DEC columns in degrees)."""
    from astroquery.exceptions import RemoteServiceError
    from astroquery.ipac.ned import Ned

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            table = Ned.query_object(name)
    except RemoteServiceError as exc:
        if "not recognized" in str(exc) or "not currently recognized" in str(exc):
            return None
        raise
    if table is None or len(table) == 0:
        return None
    row = table[0]
    ra, dec = _finite(row["RA"]), _finite(row["DEC"])
    if ra is None or dec is None:
        return None
    otype = _clean(row["Type"]) if "Type" in table.colnames else None
    return ResolvedObject(name, _clean(row["Object Name"]) or name, ra, dec, "NED", otype)


DEFAULT_RESOLVERS: tuple[tuple[str, Lookup], ...] = (
    ("SIMBAD", simbad_lookup),
    ("NED", ned_lookup),
)

_CACHE_NAMESPACE = "name-resolution"

# Survey fields that SIMBAD / NED do not know by name. Centres from Euclid Collaboration:
# Moneti et al. (2022, A&A 658, A126).
KNOWN_FIELDS: dict[str, tuple[str, float, float]] = {
    "euclid deep field north": ("Euclid Deep Field North (EDF-N)", 269.733, 66.018),
    "edf-n": ("Euclid Deep Field North (EDF-N)", 269.733, 66.018),
    "edfn": ("Euclid Deep Field North (EDF-N)", 269.733, 66.018),
    "euclid deep field south": ("Euclid Deep Field South (EDF-S)", 61.241, -48.423),
    "edf-s": ("Euclid Deep Field South (EDF-S)", 61.241, -48.423),
    "edfs": ("Euclid Deep Field South (EDF-S)", 61.241, -48.423),
    "euclid deep field fornax": ("Euclid Deep Field Fornax (EDF-F)", 52.932, -28.088),
    "edf-f": ("Euclid Deep Field Fornax (EDF-F)", 52.932, -28.088),
    "edff": ("Euclid Deep Field Fornax (EDF-F)", 52.932, -28.088),
}


def _normalise(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip()).lower()


def resolve_name(
    name: str,
    *,
    resolvers: Sequence[tuple[str, Lookup]] = DEFAULT_RESOLVERS,
    cache: Cache | None = None,
    use_cache: bool = True,
) -> ResolvedObject:
    """Resolve an object name to ICRS coordinates, trying each resolver in order.

    Raises ``NameResolutionError`` with a reason per resolver if none succeeds.
    """
    if not name or not name.strip():
        raise NameResolutionError("Empty object name. Give a name like 'M31' or coordinates.")
    field = KNOWN_FIELDS.get(_normalise(name).replace("euclid deep field (", "").rstrip(")"))
    if field is not None:
        return ResolvedObject(name, field[0], field[1], field[2], "built-in field list", "field")
    key = {"name": _normalise(name)}
    if use_cache:
        cache = cache or Cache()
        hit = cache.get_json(_CACHE_NAMESPACE, key)
        if isinstance(hit, dict):
            try:
                return ResolvedObject(**{**hit, "query": name})
            except TypeError:
                pass  # stale entry from an older format; re-resolve

    reasons: list[str] = []
    service_error = False
    for source, lookup in resolvers:
        try:
            result = lookup(name)
        except Exception as exc:
            service_error = True
            reasons.append(f"{source}: service error ({type(exc).__name__}: {short_message(exc)})")
            continue
        if result is None:
            reasons.append(f"{source}: not found")
            continue
        if use_cache and cache is not None:
            cache.put_json(_CACHE_NAMESPACE, key, asdict(result))
        return result

    hint = (
        "The resolver services may be down; try again shortly, or give coordinates instead."
        if service_error
        else "Check the spelling, try another designation (e.g. 'NGC 224' for 'M31'), "
        "or give coordinates as 'RA Dec' in degrees."
    )
    raise NameResolutionError(f"Could not resolve '{name}' ({'; '.join(reasons)}). {hint}")
