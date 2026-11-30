"""Parse a target given as coordinates or an object name into an ICRS ``SkyCoord``.

Accepted forms (case-insensitive):

- decimal degrees: ``"10.684 41.269"``, ``"10.684, +41.269"``
- sexagesimal (RA in hours): ``"00:42:44.3 +41:16:09"``, ``"00h42m44.3s +41d16m09s"``,
  ``"00 42 44.3 +41 16 09"``
- galactic, by prefix or ``frame="galactic"``: ``"gal 121.17 -21.57"``,
  ``"galactic: 121.17, -21.57"`` (l and b in degrees)
- an object name: ``"M31"``, ``"NGC 1300"``, ``"3C 273"`` (resolved via SIMBAD, then NED)
- a ``SkyCoord`` or an ``(ra, dec)`` tuple in degrees
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias

from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.core.errors import InvalidCoordinateError
from agentic_astronomer.core.resolve import ResolvedObject, resolve_name

TargetKind = Literal["skycoord", "degrees", "sexagesimal", "name"]
Target: TypeAlias = str | SkyCoord | tuple[float, float]

_GALACTIC_PREFIX = re.compile(r"^\s*gal(?:actic)?\s*[:=]?\s+|^\s*gal(?:actic)?\s*[:=]\s*", re.I)
_SEXAGESIMAL_CHARS = re.compile(r"[0-9\s:+\-.,hdms°'\"]+", re.I)


@dataclass(frozen=True)
class ParsedTarget:
    """A parsed target and how it was interpreted."""

    coord: SkyCoord
    """Always ICRS."""
    kind: TargetKind
    input_frame: str
    resolved: ResolvedObject | None = None

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ra_deg": round(float(self.coord.ra.deg), 7),
            "dec_deg": round(float(self.coord.dec.deg), 7),
            "interpreted_as": self.kind,
            "input_frame": self.input_frame,
        }
        if self.resolved:
            out["resolved"] = self.resolved.summary()
        return out


def _two_floats(text: str) -> tuple[float, float] | None:
    parts = [p for p in re.split(r"[\s,]+", text.strip()) if p]
    if len(parts) != 2:
        return None
    try:
        a, b = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (math.isfinite(a) and math.isfinite(b)):
        raise InvalidCoordinateError(f"Coordinates must be finite numbers, got {text!r}.")
    return a, b


def _looks_sexagesimal(text: str) -> bool:
    stripped = text.strip()
    return bool(
        stripped
        and (stripped[0].isdigit() or stripped[0] in "+-")
        and _SEXAGESIMAL_CHARS.fullmatch(stripped)
    )


def _from_degrees(a: float, b: float, frame: str, original: str) -> SkyCoord:
    try:
        return SkyCoord(a * u.deg, b * u.deg, frame=frame).icrs
    except (ValueError, TypeError) as exc:
        lat = "b" if frame == "galactic" else "Dec"
        raise InvalidCoordinateError(
            f"Invalid coordinates {original!r} in frame {frame!r}: {exc}. "
            f"{lat} must be between -90 and +90 degrees."
        ) from exc


def parse_target(
    target: Target,
    *,
    frame: str = "icrs",
    resolver: Callable[[str], ResolvedObject] = resolve_name,
) -> ParsedTarget:
    """Parse ``target`` (see module docstring for accepted forms)."""
    if isinstance(target, SkyCoord):
        if not target.isscalar:
            raise InvalidCoordinateError("Expected a single position, got an array SkyCoord.")
        return ParsedTarget(target.icrs, "skycoord", target.frame.name)

    if isinstance(target, tuple):
        if len(target) != 2:
            raise InvalidCoordinateError(f"Expected (ra, dec) in degrees, got {target!r}.")
        a, b = float(target[0]), float(target[1])
        return ParsedTarget(_from_degrees(a, b, frame, repr(target)), "degrees", frame)

    if not isinstance(target, str) or not target.strip():
        raise InvalidCoordinateError(
            "Empty target. Give an object name (e.g. 'M31') or 'RA Dec' in degrees."
        )

    text = target.strip()
    match = _GALACTIC_PREFIX.match(text)
    if match:
        frame, text = "galactic", text[match.end() :]

    degrees = _two_floats(text)
    if degrees is not None:
        return ParsedTarget(_from_degrees(*degrees, frame, target), "degrees", frame)

    if _looks_sexagesimal(text):
        unit = (u.deg, u.deg) if frame == "galactic" else (u.hourangle, u.deg)
        try:
            coord = SkyCoord(text.replace(",", " "), unit=unit, frame=frame).icrs
        except (ValueError, TypeError) as exc:
            raise InvalidCoordinateError(
                f"Could not parse {target!r} as sexagesimal coordinates ({exc}). "
                "Use e.g. '00:42:44.3 +41:16:09' (RA in hours) or decimal degrees."
            ) from exc
        return ParsedTarget(coord, "sexagesimal", frame)

    if match:
        raise InvalidCoordinateError(
            f"{target!r}: a galactic target must be 'l b' in degrees, not a name."
        )
    resolved = resolver(text)
    return ParsedTarget(resolved.coord, "name", "icrs", resolved)


def parse_coordinates(
    target: Target,
    *,
    frame: str = "icrs",
    resolver: Callable[[str], ResolvedObject] = resolve_name,
) -> SkyCoord:
    """Parse ``target`` and return just the ICRS ``SkyCoord``."""
    return parse_target(target, frame=frame, resolver=resolver).coord
