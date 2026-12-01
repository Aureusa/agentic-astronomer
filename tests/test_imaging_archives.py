"""Offline tests for the Pan-STARRS and Legacy Surveys cutout archives (fake HTTP)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS

from agentic_astronomer.core.coverage import AllSky
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    OutsideCoverageError,
)


def fits_bytes(ra: float, dec: float, n: int, scale: float, fill: float = 1.0) -> bytes:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, dec]
    wcs.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    wcs.wcs.cdelt = [-scale / 3600, scale / 3600]
    buf = io.BytesIO()
    fits.PrimaryHDU(np.full((n, n), fill, np.float32), header=wcs.to_header()).writeto(buf)
    return buf.getvalue()


class Resp:
    def __init__(self, content: bytes = b"", text: str = "", status: int = 200) -> None:
        self.content, self.text, self.status_code = content, text, status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeHTTP:
    def __init__(self, handler: Any) -> None:
        self.handler, self.calls = handler, []

    def get(self, url: str, params: dict[str, Any] | None = None, timeout: float = 0) -> Resp:
        self.calls.append((url, params))
        return self.handler(url, params or {})


def test_panstarrs_cutout(tmp_path: Path) -> None:
    from agentic_astronomer.archives.panstarrs import FILENAMES_URL, PanSTARRS

    listing = (
        "projcell subcell ra dec filter mjd type filename shortname badflag\n"
        "1360 59 150.1 2.2 r 0.0 stack /rings/x.stk.r.unconv.fits x.stk.r.unconv.fits 0\n"
    )

    def handler(url: str, params: dict[str, Any]) -> Resp:
        if url == FILENAMES_URL:
            return Resp(text=listing)
        assert params["red"] == "/rings/x.stk.r.unconv.fits" and params["size"] == 240
        return Resp(content=fits_bytes(params["ra"], params["dec"], 240, 0.25))

    http = FakeHTTP(handler)
    result = PanSTARRS(session=http).cutout(
        SkyCoord(150.1, 2.2, unit="deg"), 60, band="r", out_dir=tmp_path
    )
    assert result.shape == (240, 240) and result.pixel_scale_arcsec == pytest.approx(0.25)
    assert result.provenance_path and result.provenance_path.exists()
    with pytest.raises(InvalidQueryError):
        PanSTARRS(session=http).cutout(SkyCoord(150.1, 2.2, unit="deg"), 60, band="u")
    with pytest.raises(OutsideCoverageError):
        PanSTARRS(session=http).cutout(SkyCoord(150.1, -60, unit="deg"), 60, band="r")


def test_legacysurvey_cutout_and_empty_band(tmp_path: Path) -> None:
    from agentic_astronomer.archives.legacysurvey import LegacySurvey

    def handler(url: str, params: dict[str, Any]) -> Resp:
        fill = 0.0 if params["bands"] == "i" else 1.0
        return Resp(content=fits_bytes(params["ra"], params["dec"], params["size"], 0.262, fill))

    archive = LegacySurvey(session=FakeHTTP(handler))
    archive._coverage = AllSky()
    result = archive.cutout(SkyCoord(150.1, 2.2, unit="deg"), 30, band="r", out_dir=tmp_path)
    assert result.shape == (115, 115)
    with pytest.raises(ArchiveUnavailableError, match="empty"):
        archive.cutout(SkyCoord(150.1, 2.2, unit="deg"), 30, band="i", out_dir=tmp_path)
