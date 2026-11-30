"""Recorded responses from the real archives (tests/cassettes/), replayed offline.

Re-record with ``pytest tests/test_recorded.py --record-mode=rewrite`` (needs network).
Coverage maps are replaced by ``AllSky`` here so cassettes stay small; coverage itself
is tested in test_coverage.py and by the @remote smoke tests below.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.archives import get_archive
from agentic_astronomer.archives.euclid import EuclidDR1
from agentic_astronomer.archives.gaia import GaiaDR3
from agentic_astronomer.core.coverage import AllSky
from agentic_astronomer.core.errors import OutsideCoverageError

EDFS = SkyCoord(61.24 * u.deg, -48.42 * u.deg)
M31 = SkyCoord(10.6847 * u.deg, 41.269 * u.deg)


@pytest.fixture(autouse=True)
def output_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_ASTRONOMER_OUTPUT", str(tmp_path / "out"))


class GaiaAIPOnly(GaiaDR3):
    """Record against the AIP mirror only (failover is tested with fakes)."""

    endpoints = (GaiaDR3.endpoints[1],)


@pytest.mark.vcr
def test_gaia_cone_recorded() -> None:
    result = GaiaAIPOnly().cone_search(M31, 20, max_rows=10)
    assert 0 < result.n_rows <= 10
    assert "phot_g_mean_mag" in result.columns


@pytest.mark.vcr
def test_euclid_dr1_cone_recorded() -> None:
    result = EuclidDR1(coverage=AllSky()).cone_search(EDFS, 10, max_rows=10)
    assert result.n_rows > 0
    assert result.columns[:3] == ["object_id", "right_ascension", "declination"]


@pytest.mark.vcr
def test_euclid_dr1_cutout_recorded() -> None:
    result = EuclidDR1(coverage=AllSky()).cutout(EDFS, 4, band="VIS")
    assert result.shape[0] > 30
    assert result.pixel_scale_arcsec == pytest.approx(0.1, rel=0.01)


@pytest.mark.remote
def test_live_gaia() -> None:
    gaia = get_archive("gaia")
    assert gaia.status().available
    assert gaia.cone_search(M31, 10, max_rows=5).n_rows > 0


@pytest.mark.remote
def test_live_euclid_dr1() -> None:
    dr1 = get_archive("euclid-dr1")
    assert dr1.status().available
    assert dr1.check_coverage(EDFS).covered is True
    with pytest.raises(OutsideCoverageError):
        dr1.cone_search(M31, 10)
    assert dr1.cone_search(EDFS, 10, max_rows=5).n_rows > 0
    assert dr1.cutout(EDFS, 4, band="NIR_H").shape[0] > 30


@pytest.mark.remote
def test_live_euclid_q1() -> None:
    q1 = get_archive("euclid-q1")
    assert q1.check_coverage(EDFS).covered is True
    assert q1.cone_search(EDFS, 10, max_rows=5).n_rows > 0


@pytest.mark.vcr
def test_vizier_cone_recorded() -> None:
    from agentic_astronomer.archives.vizier import VizieR

    archive = VizieR()
    archive._coverages["I/355/gaiadr3"] = AllSky()
    result = archive.cone_search(M31, 10, table="I/355/gaiadr3", max_rows=5)
    assert result.n_rows > 0
    assert result.columns[0] == "_r"


@pytest.mark.vcr
def test_hips2fits_cutout_recorded() -> None:
    from agentic_astronomer.archives.hips2fits import Hips2Fits

    result = Hips2Fits().cutout(M31, 20, band="DSS2-red")
    assert result.shape == (25, 25)
    assert result.wcs_center == pytest.approx((10.6847, 41.269), abs=1e-3)


@pytest.mark.remote
def test_live_vizier_and_hips2fits() -> None:
    assert get_archive("vizier").cone_search(M31, 10, table="I/355/gaiadr3").n_rows > 0
    assert get_archive("hips2fits").cutout(M31, 30, band="2MASS-K").shape[0] > 0


@pytest.mark.remote
def test_live_mast() -> None:
    mast = get_archive("mast")
    found = mast.search_products(M31, 5, filters={"obs_collection": "HST"}, max_rows=5)
    assert found.n_rows > 0
    assert mast.cutout(M31, 2, band="HST:F814W").shape == (50, 50)


@pytest.mark.remote
def test_live_simbad() -> None:
    result = get_archive("simbad").cone_search(M31, 60, max_rows=5)
    assert result.n_rows > 0
    assert "main_id" in result.columns
