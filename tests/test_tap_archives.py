"""TapArchive, Gaia and Euclid with fake services (no network)."""

from __future__ import annotations

from pathlib import Path

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table
from pyvo.dal.exceptions import DALFormatError, DALQueryError, DALServiceError

from agentic_astronomer.archives import get_archive, list_archives
from agentic_astronomer.archives.euclid import (
    DR1,
    EuclidDR1,
    EuclidQ1,
    normalise_band,
)
from agentic_astronomer.archives.gaia import GaiaDR3
from agentic_astronomer.archives.tap import TapArchive, TapEndpoint
from agentic_astronomer.core.auth import Credentials
from agentic_astronomer.core.coverage import AllSky, Coverage, DecRange
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    AuthenticationFailedError,
    InvalidQueryError,
    OutsideCoverageError,
)
from agentic_astronomer.core.provenance import read_provenance
from fakes import FakeEuclidClient, FakeTapService, factory, sources_table

EDFS = SkyCoord(61.24 * u.deg, -48.42 * u.deg)
PRIMARY, MIRROR = "https://primary/tap", "https://mirror/tap"


@pytest.fixture(autouse=True)
def output_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENTIC_ASTRONOMER_OUTPUT", str(tmp_path / "out"))
    return tmp_path / "out"


class SouthOnly(TapArchive):
    name = "south-only"
    endpoints = (TapEndpoint("primary", PRIMARY), TapEndpoint("mirror", MIRROR))
    cone_table = "cat.sources"
    default_columns = ("source_id", "ra", "dec")
    release = "Test DR1"
    _coverage = DecRange(-90, 0, "southern sky")

    def coverage(self) -> Coverage:
        return self._coverage

    def citation(self) -> str:
        return "Cite the test survey."


# --- TapArchive ------------------------------------------------------------------------


def test_cone_search_writes_table_and_provenance() -> None:
    primary = FakeTapService(sources_table(3))
    archive = SouthOnly(factory({PRIMARY: primary, MIRROR: FakeTapService(sources_table(0))}))
    result = archive.cone_search(EDFS, 10, max_rows=5)
    assert result.n_rows == 3
    assert not result.truncated
    assert result.path.is_file()
    adql, maxrec = primary.queries[0]
    assert adql.startswith("SELECT TOP 6 source_id, ra, dec, DISTANCE(")
    assert maxrec == 6
    prov = read_provenance(result.path)
    assert prov.archive == "south-only"
    assert prov.release == "Test DR1"
    assert prov.citation == "Cite the test survey."
    assert prov.service_url == PRIMARY
    assert "TOP 6" in str(prov.query)
    assert result.summary()["provenance"].endswith(".provenance.json")


def test_truncation_detected() -> None:
    archive = SouthOnly(
        factory(
            {PRIMARY: FakeTapService(sources_table(6)), MIRROR: FakeTapService(sources_table(0))}
        )
    )
    result = archive.cone_search(EDFS, 10, max_rows=5)
    assert result.truncated
    assert result.n_rows == 5


def test_outside_coverage_raises_before_querying() -> None:
    primary = FakeTapService(sources_table(3))
    archive = SouthOnly(factory({PRIMARY: primary, MIRROR: primary}))
    with pytest.raises(OutsideCoverageError, match="outside the footprint"):
        archive.cone_search(SkyCoord(10 * u.deg, 41 * u.deg), 10)
    assert primary.queries == []


def test_partial_coverage_becomes_a_note() -> None:
    archive = SouthOnly(
        factory(
            {PRIMARY: FakeTapService(sources_table(1)), MIRROR: FakeTapService(sources_table(0))}
        )
    )
    result = archive.cone_search(SkyCoord(10 * u.deg, 0 * u.deg), 60)
    assert any("partly inside" in n for n in result.notes)


@pytest.mark.parametrize(
    "error",
    [DALServiceError("HTTP 503"), DALFormatError(ValueError("syntax error")), ConnectionError("x")],
)
def test_failover_to_mirror_is_reported(error: Exception) -> None:
    archive = SouthOnly(
        factory({PRIMARY: FakeTapService(error), MIRROR: FakeTapService(sources_table(2))})
    )
    result = archive.cone_search(EDFS, 10)
    assert result.n_rows == 2
    assert result.notes and result.notes[-1].startswith(
        "Served by mirror (https://mirror/tap) because primary"
    )
    assert read_provenance(result.path).service_url == MIRROR


def test_maintenance_page_message() -> None:
    archive = SouthOnly(
        factory(
            {
                PRIMARY: FakeTapService(DALFormatError(ValueError("1:0: syntax error"))),
                MIRROR: FakeTapService(sources_table(1)),
            }
        )
    )
    result = archive.cone_search(EDFS, 10)
    assert "not a VOTable (often a maintenance page)" in result.notes[-1]


def test_all_endpoints_down() -> None:
    archive = SouthOnly(
        factory(
            {
                PRIMARY: FakeTapService(ConnectionError("a")),
                MIRROR: FakeTapService(ConnectionError("b")),
            }
        )
    )
    with pytest.raises(ArchiveUnavailableError, match="archive_status"):
        archive.cone_search(EDFS, 10)


def test_bad_query_does_not_fail_over() -> None:
    mirror = FakeTapService(sources_table(1))
    archive = SouthOnly(
        factory({PRIMARY: FakeTapService(DALQueryError("Column nope not found")), MIRROR: mirror})
    )
    with pytest.raises(InvalidQueryError, match="Column nope not found"):
        archive.query("SELECT nope FROM cat.sources")
    assert mirror.queries == []


def test_query_and_validation() -> None:
    primary = FakeTapService(Table({"a": [1, 2]}))
    archive = SouthOnly(factory({PRIMARY: primary, MIRROR: primary}))
    result = archive.query("SELECT a FROM t", max_rows=10)
    assert result.n_rows == 2
    assert primary.queries[0][0] == "SELECT TOP 11 a FROM t"
    with pytest.raises(InvalidQueryError):
        archive.query("   ")
    with pytest.raises(InvalidQueryError):
        archive.cone_search(EDFS, 10, columns=["ra; DROP"])
    with pytest.raises(InvalidQueryError):
        archive.cone_search(EDFS, 0)


# --- Gaia --------------------------------------------------------------------------------


def test_gaia_registered_with_mirror() -> None:
    gaia = get_archive("gaia")
    assert isinstance(gaia, GaiaDR3)
    assert [e.label for e in gaia.endpoints] == ["ESA Gaia Archive", "AIP mirror"]
    assert gaia.coverage().kind == "all_sky"
    assert "Vallenari" in gaia.citation()


def test_gaia_cone_uses_gaia_columns() -> None:
    esa, aip = GaiaDR3.endpoints[0].url, GaiaDR3.endpoints[1].url
    service = FakeTapService(sources_table(2))
    gaia = GaiaDR3(factory({esa: service, aip: service}))
    gaia.cone_search(SkyCoord(10.68 * u.deg, 41.27 * u.deg), 30)
    adql = service.queries[0][0]
    assert "FROM gaiadr3.gaia_source" in adql
    assert "parallax" in adql and "phot_g_mean_mag" in adql


# --- Euclid ------------------------------------------------------------------------------


def mosaic_table(adql: str) -> Table:
    assert "FROM dr1.mosaic_product" in adql or "FROM q1.mosaic_product" in adql
    return Table(
        {
            "tile_index": [102021014],
            "file_path": ["/data/euclid/repository_dr1/DR1/R2/MER/102021014/VIS"],
            "file_name": ["EUC_MER_BGSUB-MOSAIC-VIS_TILE102021014.fits"],
            "data_set_release": ["DR1_R2"],
            "creation_date": ["2025-08-28"],
            "dist": [0.08],
        }
    )


def euclid(cls: type = EuclidDR1, **client_kwargs: str) -> EuclidDR1:
    service = FakeTapService(mosaic_table)
    return cls(  # type: ignore[no-any-return]
        client=FakeEuclidClient(**client_kwargs),
        service_factory=lambda url: service,
        coverage=AllSky(),
    )


def test_euclid_registered_releases() -> None:
    names = [a["name"] for a in list_archives()]
    assert {"euclid-dr1", "euclid-q1"} <= set(names)
    dr1 = get_archive("euclid-dr1")
    assert dr1.cone_table == "dr1.mer_catalogue_wide_survey"
    assert get_archive("euclid-q1").cone_table == "q1.mer_catalogue"
    assert "10.57780/esa-d079c51" in dr1.citation()
    assert "10.57780/esa-2853f3b" in get_archive("euclid-q1").citation()
    assert dr1.describe()["login"] == {"method": "password", "required": False}


def test_euclid_cone_uses_mer_columns() -> None:
    service = FakeTapService(sources_table(1))
    archive = EuclidDR1(
        client=FakeEuclidClient(), service_factory=lambda url: service, coverage=AllSky()
    )
    archive.cone_search(EDFS, 5)
    adql = service.queries[0][0]
    assert "FROM dr1.mer_catalogue_wide_survey" in adql
    assert "POINT('ICRS', right_ascension, declination)" in adql


@pytest.mark.parametrize(
    ("band", "expected"),
    [(None, "VIS"), ("vis", "VIS"), ("H", "NIR_H"), ("nir-j", "NIR_J"), ("YE", "NIR_Y")],
)
def test_band_normalisation(band: str | None, expected: str) -> None:
    assert normalise_band(band) == expected


def test_unknown_band() -> None:
    with pytest.raises(InvalidQueryError, match="Unknown Euclid band"):
        normalise_band("K")


def test_euclid_cutout() -> None:
    archive = euclid()
    result = archive.cutout(EDFS, 4, band="H")
    call = archive.client.cutout_calls[0]
    assert call["instrument"] == "NISP"
    assert call["id"] == "102021014"
    assert call["file_path"].endswith("/VIS/EUC_MER_BGSUB-MOSAIC-VIS_TILE102021014.fits")
    assert call["radius"].to_value(u.arcsec) == pytest.approx(2)
    assert result.path.is_file()
    assert result.band == "NIR_H"
    assert result.shape == (41, 41)
    assert result.wcs_center == pytest.approx((61.24, -48.42), abs=1e-5)
    prov = read_provenance(result.path)
    assert prov.release == "Euclid DR1"
    assert prov.extra["tile"]["tile_index"] == 102021014


def test_euclid_cutout_picks_fits_among_extracted_files() -> None:
    result = euclid(cutout="extra-files").cutout(EDFS, 4)
    assert result.path.suffix == ".fits"
    assert not list(result.path.parent.glob("README.txt"))


@pytest.mark.parametrize("mode", ["none", "raise"])
def test_euclid_cutout_failures_are_actionable(mode: str) -> None:
    with pytest.raises(ArchiveUnavailableError, match="Try again later"):
        euclid(cutout=mode).cutout(EDFS, 4)


def test_euclid_cutout_size_limit() -> None:
    with pytest.raises(InvalidQueryError, match="size_arcsec"):
        euclid().cutout(EDFS, 10_000)


def test_euclid_no_tile_found() -> None:
    archive = EuclidDR1(
        client=FakeEuclidClient(),
        service_factory=lambda url: FakeTapService(mosaic_table("FROM dr1.mosaic_product")[:0]),
        coverage=AllSky(),
    )
    with pytest.raises(ArchiveUnavailableError, match="No Euclid DR1 VIS mosaic"):
        archive.cutout(EDFS, 4)


def test_euclid_login_checks_astroquery_result() -> None:
    archive = euclid(password="right")
    archive.login(Credentials("bob", "right"))
    assert archive.logged_in
    rejected = euclid(password="right")
    with pytest.raises(AuthenticationFailedError, match="rejected"):
        rejected.login(Credentials("bob", "wrong"))
    assert not rejected.logged_in


def test_q1_uses_q1_tables() -> None:
    archive = euclid(EuclidQ1)
    assert archive.cone_table == "q1.mer_catalogue"
    assert archive.release == "Euclid Q1"


def test_dr1_constants() -> None:
    assert DR1.mosaic_table == "dr1.mosaic_product"
    assert len(DR1.other_catalogues) == 4
