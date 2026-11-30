from __future__ import annotations

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.core.coords import parse_coordinates, parse_target
from agentic_astronomer.core.errors import InvalidCoordinateError, NameResolutionError
from agentic_astronomer.core.resolve import ResolvedObject

M31 = SkyCoord("00h42m44.3s +41d16m09s", frame="icrs")


def fake_resolver(name: str) -> ResolvedObject:
    if name.replace(" ", "").lower() in {"m31", "ngc224"}:
        return ResolvedObject(name, "M  31", M31.ra.deg, M31.dec.deg, "SIMBAD", "AGN")
    if name == "3C 273":
        return ResolvedObject(name, "3C 273", 187.2779, 2.0524, "SIMBAD", "QSO")
    raise NameResolutionError(f"Could not resolve '{name}'")


def no_resolver(name: str) -> ResolvedObject:
    raise AssertionError(f"resolver should not be called, got {name!r}")


def _close(coord: SkyCoord, other: SkyCoord, arcsec: float = 0.5) -> bool:
    return bool(coord.separation(other) < arcsec * u.arcsec)


@pytest.mark.parametrize(
    "text",
    ["10.6846 41.2692", "10.6846, 41.2692", "10.6846,+41.2692", "  10.6846   41.2692  "],
)
def test_decimal_degrees(text: str) -> None:
    parsed = parse_target(text, resolver=no_resolver)
    assert parsed.kind == "degrees"
    assert parsed.coord.ra.deg == pytest.approx(10.6846)
    assert parsed.coord.dec.deg == pytest.approx(41.2692)


@pytest.mark.parametrize(
    "text",
    [
        "00:42:44.3 +41:16:09",
        "00h42m44.3s +41d16m09s",
        "00 42 44.3 +41 16 09",
        "00:42:44.3, +41:16:09",
    ],
)
def test_sexagesimal(text: str) -> None:
    parsed = parse_target(text, resolver=no_resolver)
    assert parsed.kind == "sexagesimal"
    assert _close(parsed.coord, M31)


@pytest.mark.parametrize("text", ["gal 121.1743 -21.5733", "galactic: 121.1743, -21.5733"])
def test_galactic_prefix(text: str) -> None:
    parsed = parse_target(text, resolver=no_resolver)
    assert parsed.input_frame == "galactic"
    assert parsed.coord.frame.name == "icrs"
    assert _close(parsed.coord, M31, arcsec=5)


def test_galactic_frame_argument() -> None:
    coord = parse_coordinates("121.1743 -21.5733", frame="galactic", resolver=no_resolver)
    assert _close(coord, M31, arcsec=5)


@pytest.mark.parametrize("name", ["M31", "M 31", "NGC 224", "3C 273"])
def test_object_names_go_to_resolver(name: str) -> None:
    parsed = parse_target(name, resolver=fake_resolver)
    assert parsed.kind == "name"
    assert parsed.resolved is not None
    assert parsed.summary()["resolved"]["resolved_by"] == "SIMBAD"


def test_unknown_name_raises() -> None:
    with pytest.raises(NameResolutionError):
        parse_coordinates("Not A Real Object", resolver=fake_resolver)


def test_skycoord_and_tuple_inputs() -> None:
    gal = M31.galactic
    assert _close(parse_coordinates(gal, resolver=no_resolver), M31)
    assert parse_target(gal, resolver=no_resolver).input_frame == "galactic"
    coord = parse_coordinates((10.6846, 41.2692), resolver=no_resolver)
    assert coord.dec.deg == pytest.approx(41.2692)


@pytest.mark.parametrize("bad", ["10 95", "10 -91", "", "   ", "nan 10"])
def test_invalid_inputs(bad: str) -> None:
    with pytest.raises(InvalidCoordinateError):
        parse_coordinates(bad, resolver=no_resolver)


def test_bad_sexagesimal_is_an_error_not_a_name() -> None:
    with pytest.raises(InvalidCoordinateError, match="sexagesimal"):
        parse_coordinates("25:99:99 +41:16:09:12", resolver=no_resolver)


def test_galactic_prefix_with_name_is_rejected() -> None:
    with pytest.raises(InvalidCoordinateError):
        parse_coordinates("gal M31", resolver=fake_resolver)


def test_array_skycoord_rejected() -> None:
    with pytest.raises(InvalidCoordinateError):
        parse_coordinates(SkyCoord([1, 2] * u.deg, [3, 4] * u.deg), resolver=no_resolver)
