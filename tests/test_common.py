from __future__ import annotations

from typing import Any

import pytest
import requests
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.archives import _common
from agentic_astronomer.archives._common import (
    cone_adql,
    limit_adql,
    validate_columns,
    validate_radius,
    vosi_available,
)
from agentic_astronomer.core.errors import InvalidQueryError
from agentic_astronomer.core.output import output_dir, output_path


@pytest.mark.parametrize(
    ("adql", "expected"),
    [
        ("SELECT a FROM t", "SELECT TOP 11 a FROM t"),
        ("select a from t;", "SELECT TOP 11 a from t"),
        ("SELECT DISTINCT a FROM t", "SELECT DISTINCT TOP 11 a FROM t"),
        ("SELECT TOP 5 a FROM t", "SELECT TOP 5 a FROM t"),  # smaller TOP kept
        ("SELECT TOP 10 a FROM t", "SELECT TOP 10 a FROM t"),
        ("SELECT TOP 1000 a FROM t", "SELECT TOP 11 a FROM t"),  # larger TOP lowered
        ("  SELECT\n  a FROM t", "SELECT TOP 11 a FROM t"),
        ("WITH x AS (SELECT 1) SELECT * FROM x", "WITH x AS (SELECT 1) SELECT * FROM x"),
    ],
)
def test_limit_adql(adql: str, expected: str) -> None:
    assert limit_adql(adql, 10) == expected


def test_limit_adql_rejects_bad_max() -> None:
    with pytest.raises(ValueError):
        limit_adql("SELECT a FROM t", 0)


def test_validate_columns() -> None:
    assert validate_columns(["ra", "dec", "flux_vis_psf"]) == ["ra", "dec", "flux_vis_psf"]
    with pytest.raises(InvalidQueryError, match="Invalid column"):
        validate_columns(["ra", "dec; DROP TABLE x"])
    with pytest.raises(InvalidQueryError):
        validate_columns(["ra*2"])


@pytest.mark.parametrize("radius", [0, -1, 3601])
def test_validate_radius(radius: float) -> None:
    with pytest.raises(InvalidQueryError, match="radius_arcsec"):
        validate_radius(radius)


def test_cone_adql() -> None:
    adql = cone_adql(
        "gaiadr3.gaia_source", "ra", "dec", ["source_id"], SkyCoord(10, 41, unit="deg"), 36
    )
    assert adql.startswith(
        "SELECT source_id, DISTANCE(POINT('ICRS', ra, dec), POINT('ICRS', 10.0, 41.0)) * 3600"
    )
    assert "CIRCLE('ICRS', 10.0, 41.0, 0.01)" in adql
    assert adql.endswith("ORDER BY dist_arcsec")


def test_output_paths(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_ASTRONOMER_OUTPUT", str(tmp_path))
    assert output_dir() == tmp_path
    coord = SkyCoord(61.24 * u.deg, -48.42 * u.deg)
    a = output_path("euclid-dr1", "cone", {"r": 10}, ".ecsv", coord=coord)
    b = output_path("euclid-dr1", "cone", {"r": 10}, ".ecsv", coord=coord)
    c = output_path("euclid-dr1", "cone", {"r": 11}, ".ecsv", coord=coord)
    assert a == b != c
    assert a.parent == tmp_path / "euclid-dr1"
    assert a.name.startswith("euclid-dr1_cone_ra61.24000_dec-48.42000_")
    monkeypatch.delenv("AGENTIC_ASTRONOMER_OUTPUT")
    assert output_dir().name == "agentic-astronomer-data"


class FakeResponse:
    def __init__(self, text: str, status: int = 200) -> None:
        self.text = text
        self.status_code = status
        self.ok = status < 400


def _patch_get(monkeypatch: pytest.MonkeyPatch, response: FakeResponse | Exception) -> None:
    def fake_get(url: str, timeout: float) -> FakeResponse:
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(_common.requests, "get", fake_get)


def test_vosi_available_true(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = (
        '<vosi:availability xmlns:vosi="x"><vosi:available>true</vosi:available>'
        "<vosi:note>service is accepting queries</vosi:note></vosi:availability>"
    )
    _patch_get(monkeypatch, FakeResponse(xml))
    assert vosi_available("https://x/tap") == (True, "service is accepting queries")


def test_vosi_literal_null_note(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_get(monkeypatch, FakeResponse("<available>true</available><note>null</note>"))
    assert vosi_available("https://x/tap") == (True, "available")


def test_vosi_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_get(
        monkeypatch, FakeResponse("<available>false</available><note>down for upgrade</note>")
    )
    assert vosi_available("https://x/tap") == (False, "down for upgrade")


def test_vosi_html_maintenance_page_with_200(monkeypatch: pytest.MonkeyPatch) -> None:
    page = "<html><head><title>Archive</title></head><body>Preparing for DR4</body></html>"
    _patch_get(monkeypatch, FakeResponse(page))
    ok, message = vosi_available("https://x/tap")
    assert not ok
    assert "web page instead of a VOSI availability document" in message
    assert "Preparing for DR4" in message


def test_vosi_http_error_and_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_get(monkeypatch, FakeResponse("Service Unavailable", 503))
    assert vosi_available("https://x/tap") == (
        False,
        "https://x/tap/availability returned HTTP 503",
    )
    _patch_get(monkeypatch, requests.ConnectionError("no route"))
    ok, message = vosi_available("https://x/tap")
    assert not ok
    assert "unreachable" in message
