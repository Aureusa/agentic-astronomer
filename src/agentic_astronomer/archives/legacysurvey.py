"""DESI Legacy Imaging Surveys DR10 image cutouts (NOIRLab / legacysurvey.org viewer).

Coadded images in g, r, i, z at the native 0.262"/px, in linear nanomaggies (AB zero
point 22.5), from the viewer's ``cutout.fits`` service. Usable for photometry and PSFs
(method='empirical'). Footprint: the DR10 MOC from the CDS MOCServer.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

import requests
from astropy.coordinates import SkyCoord
from astropy.io import fits

from agentic_astronomer.archives._common import finish_image
from agentic_astronomer.archives.base import Archive, ArchiveStatus, Capability
from agentic_astronomer.archives.registry import register
from agentic_astronomer.core.coverage import Coverage, MOCCoverage
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.output import output_path
from agentic_astronomer.core.results import ImageResult

CUTOUT_URL = "https://www.legacysurvey.org/viewer/cutout.fits"
PIXEL_ARCSEC = 0.262
MAX_PIXELS = 3000
MAX_SIZE_ARCSEC = 600.0
LAYER = "ls-dr10"
BANDS = ("g", "r", "i", "z")
MOC_ID = "CDS/P/DESI-Legacy-Surveys/DR10/color"


@register
class LegacySurvey(Archive):
    name = "legacysurvey"
    title = "DESI Legacy Imaging Surveys DR10 (NOIRLab)"
    description = (
        'Legacy Surveys DR10 coadds (DECaLS, BASS, MzLS, DES) in g, r, i, z at 0.262"/px, '
        "linear nanomaggies (zero point 22.5); ~20,000 deg2. Good for photometry and PSFs "
        "(method='empirical')."
    )
    capabilities = frozenset({Capability.CUTOUT, Capability.PSF})
    bands = BANDS
    max_cutout_arcsec = MAX_SIZE_ARCSEC

    def __init__(self, session: Any = None) -> None:
        self._http = session or requests
        self._coverage: Coverage | None = None

    def coverage(self) -> Coverage:
        if self._coverage is None:
            self._coverage = MOCCoverage.from_mocserver(
                MOC_ID, "Legacy Surveys DR10 footprint (CDS HiPS MOC)"
            )
        return self._coverage

    def citation(self) -> str:
        return (
            "This work used data from the DESI Legacy Imaging Surveys (Dey et al. 2019, AJ "
            "157, 168; https://www.legacysurvey.org/acknowledgment/ for the full "
            "acknowledgement, including DECaLS, BASS, MzLS and DES)."
        )

    def status(self) -> ArchiveStatus:
        try:
            r = self._http.get(
                CUTOUT_URL,
                params={"ra": 150.1, "dec": 2.2, "layer": LAYER, "size": 16, "bands": "r"},
                timeout=30,
            )
            ok = r.status_code == 200 and r.content[:6] == b"SIMPLE"
            return ArchiveStatus(self.name, ok, "available" if ok else f"HTTP {r.status_code}")
        except requests.RequestException as exc:
            return ArchiveStatus(
                self.name, False, f"unreachable ({type(exc).__name__}: {short_message(exc)})"
            )

    def cutout(
        self,
        coord: SkyCoord,
        size_arcsec: float,
        *,
        band: str | None = None,
        out_dir: Path | None = None,
    ) -> ImageResult:
        filt = (band or "r").strip().lower().removeprefix("ls-").removeprefix("legacy-")
        if filt not in BANDS:
            raise InvalidQueryError(f"Legacy Surveys band must be one of {', '.join(BANDS)}.")
        if not 0 < size_arcsec <= MAX_SIZE_ARCSEC:
            raise InvalidQueryError(
                f"size_arcsec must be > 0 and <= {MAX_SIZE_ARCSEC:g}, got {size_arcsec:g}."
            )
        notes = list(self._require_coverage(coord, size_arcsec / 2))
        icrs = coord.icrs
        npix = min(MAX_PIXELS, math.ceil(size_arcsec / PIXEL_ARCSEC))
        params: dict[str, Any] = {
            "ra": float(icrs.ra.deg),
            "dec": float(icrs.dec.deg),
            "layer": LAYER,
            "pixscale": PIXEL_ARCSEC,
            "size": npix,
            "bands": filt,
        }
        try:
            response = self._http.get(CUTOUT_URL, params=params, timeout=180)
            response.raise_for_status()
            hdul = fits.open(io.BytesIO(response.content))
        except requests.RequestException as exc:
            raise ArchiveUnavailableError(
                f"Legacy Surveys cutout service failed ({type(exc).__name__}: "
                f"{short_message(exc)}). Try again later."
            ) from exc
        except OSError as exc:
            raise ArchiveUnavailableError("Legacy Surveys did not return a FITS file.") from exc
        data = hdul[0].data
        if data is not None and not (data != 0).any():
            raise ArchiveUnavailableError(
                f"The Legacy Surveys {filt} image is empty here (no {filt} data in DR10 at this "
                "position; i band covers only part of the south)."
            )
        dest = output_path(
            self.name, f"cutout_{filt}", params, ".fits", coord=coord, out_dir=out_dir
        )
        hdul.writeto(dest, overwrite=True)
        return finish_image(
            self,
            dest,
            band=filt,
            query={"service": CUTOUT_URL, **params},
            service_url=CUTOUT_URL,
            release="Legacy Surveys DR10",
            notes=notes,
            expected=(coord, size_arcsec),
        )
