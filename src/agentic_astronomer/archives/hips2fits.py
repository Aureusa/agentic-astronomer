"""FITS cutouts from any HiPS survey via the CDS hips2fits service.

``band`` is a HiPS ID (e.g. ``CDS/P/PanSTARRS/DR1/g``) or one of the short names in
``SURVEYS``. Each survey's coverage map and pixel scale come from the CDS MOCServer, so
an off-footprint request is refused and the image is sampled near the native resolution.

The service is called directly with ``requests``: it is one HTTP GET returning FITS, and
``astroquery.hips2fits`` would add Pillow and matplotlib as dependencies (it imports
both even for FITS output).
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
from agentic_astronomer.core.coverage import (
    AllSky,
    Coverage,
    CoverageStatus,
    MOCCoverage,
    mocserver_record,
)
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    OutsideCoverageError,
    short_message,
)
from agentic_astronomer.core.output import output_path
from agentic_astronomer.core.results import ImageResult

SERVICE_URL = "https://alasky.cds.unistra.fr/hips-image-services/hips2fits"
MIN_PIXELS, MAX_PIXELS = 16, 2048
MAX_SIZE_ARCSEC = 18000.0  # 5 degrees; output is capped at 2048 px anyway

SURVEYS: dict[str, str] = {
    "DSS2-red": "CDS/P/DSS2/red",
    "DSS2-blue": "CDS/P/DSS2/blue",
    "2MASS-J": "CDS/P/2MASS/J",
    "2MASS-H": "CDS/P/2MASS/H",
    "2MASS-K": "CDS/P/2MASS/K",
    "PanSTARRS-g": "CDS/P/PanSTARRS/DR1/g",
    "PanSTARRS-r": "CDS/P/PanSTARRS/DR1/r",
    "PanSTARRS-i": "CDS/P/PanSTARRS/DR1/i",
    "PanSTARRS-z": "CDS/P/PanSTARRS/DR1/z",
    "PanSTARRS-y": "CDS/P/PanSTARRS/DR1/y",
    "WISE-W1": "CDS/P/allWISE/W1",
    "WISE-W2": "CDS/P/allWISE/W2",
    "WISE-W3": "CDS/P/allWISE/W3",
    "WISE-W4": "CDS/P/allWISE/W4",
    "GALEX-FUV": "CDS/P/GALEXGR6_7/FUV",
    "GALEX-NUV": "CDS/P/GALEXGR6_7/NUV",
    "Euclid-Q1-VIS": "CDS/P/Euclid/Q1/VIS",
}
_ALIASES = {k.lower(): v for k, v in SURVEYS.items()}
_COVERAGE = AllSky("all sky; each survey has its own footprint (checked per cutout)")


def resolve_survey(band: str | None) -> str:
    if not band or not band.strip():
        raise InvalidQueryError(
            "hips2fits needs a survey: pass band as a short name "
            f"({', '.join(SURVEYS)}) or any HiPS ID such as 'CDS/P/DSS2/red'."
        )
    band = band.strip()
    if band.lower() in _ALIASES:
        return _ALIASES[band.lower()]
    if "/" in band:
        return band
    raise InvalidQueryError(
        f"Unknown survey {band!r}. Use one of {', '.join(SURVEYS)} or a HiPS ID "
        "(browse them at https://aladin.cds.unistra.fr/hips/list)."
    )


@register
class Hips2Fits(Archive):
    name = "hips2fits"
    title = "hips2fits (CDS): cutouts from any HiPS survey"
    description = (
        "FITS cutouts from any of the ~1,000 HiPS image surveys (DSS2, 2MASS, Pan-STARRS, "
        "AllWISE, GALEX, ...). Pass the survey as band: a short name or a HiPS ID."
    )
    capabilities = frozenset({Capability.CUTOUT, Capability.PSF})
    bands = tuple(SURVEYS)
    max_cutout_arcsec = MAX_SIZE_ARCSEC
    service_url = SERVICE_URL

    def __init__(self, session: Any = None) -> None:
        self._http = session or requests
        self._coverages: dict[str, Coverage] = {}

    def coverage(self) -> Coverage:
        return _COVERAGE

    def survey_coverage(self, hips_id: str) -> Coverage:
        if hips_id not in self._coverages:
            self._coverages[hips_id] = MOCCoverage.from_mocserver(hips_id, f"HiPS {hips_id}")
        return self._coverages[hips_id]

    def citation(self) -> str:
        return (
            "This research has made use of the hips2fits service of CDS, Strasbourg "
            "(https://alasky.cds.unistra.fr/hips-image-services/hips2fits) and of the HiPS "
            "standard (Fernique et al. 2015, A&A 578, A114). Also acknowledge the survey "
            "itself (its credit line is in the provenance file)."
        )

    def status(self) -> ArchiveStatus:
        params = {
            "hips": "CDS/P/DSS2/red",
            "width": 16,
            "height": 16,
            "fov": 0.01,
            "ra": 0,
            "dec": 0,
            "projection": "TAN",
            "format": "fits",
        }
        try:
            response = self._http.get(SERVICE_URL, params=params, timeout=30)
            ok = response.status_code == 200 and "fits" in response.headers.get("content-type", "")
            message = "available" if ok else f"HTTP {response.status_code}"
        except requests.RequestException as exc:
            ok, message = False, f"unreachable ({type(exc).__name__}: {short_message(exc)})"
        return ArchiveStatus(self.name, ok, message)

    def cutout(
        self,
        coord: SkyCoord,
        size_arcsec: float,
        *,
        band: str | None = None,
        out_dir: Path | None = None,
    ) -> ImageResult:
        hips_id = resolve_survey(band)
        if not 0 < size_arcsec <= MAX_SIZE_ARCSEC:
            raise InvalidQueryError(
                f"size_arcsec must be > 0 and <= {MAX_SIZE_ARCSEC:g}, got {size_arcsec:g}."
            )
        record = mocserver_record(hips_id)
        if record is None:
            raise InvalidQueryError(
                f"Unknown HiPS survey {hips_id!r}. Browse IDs at "
                "https://aladin.cds.unistra.fr/hips/list."
            )
        if record.get("dataproduct_type") not in (None, "image", "cube"):
            raise InvalidQueryError(
                f"{hips_id} is a {record.get('dataproduct_type')}, not an image survey."
            )

        notes: list[str] = []
        check = self.survey_coverage(hips_id).check(coord, size_arcsec / 2)
        if check.status is CoverageStatus.OUTSIDE:
            raise OutsideCoverageError(f"hips2fits {hips_id}: {check.message}")
        if check.status in (CoverageStatus.PARTIAL, CoverageStatus.UNKNOWN):
            notes.append(check.message)

        npix = self._pixels(size_arcsec, record, notes)
        icrs = coord.icrs
        params = {
            "hips": hips_id,
            "width": npix,
            "height": npix,
            "fov": size_arcsec / 3600.0,
            "ra": float(icrs.ra.deg),
            "dec": float(icrs.dec.deg),
            "projection": "TAN",
            "format": "fits",
        }
        try:
            response = self._http.get(SERVICE_URL, params=params, timeout=120)
        except requests.RequestException as exc:
            raise ArchiveUnavailableError(
                f"hips2fits unreachable ({type(exc).__name__}: {short_message(exc)}). "
                "Try again later."
            ) from exc
        if response.status_code == 400:
            raise InvalidQueryError(f"hips2fits rejected the request: {response.text[:300]}")
        if response.status_code != 200:
            raise ArchiveUnavailableError(
                f"hips2fits returned HTTP {response.status_code}. Try again later."
            )
        try:
            hdul = fits.open(io.BytesIO(response.content))
        except OSError as exc:
            raise ArchiveUnavailableError("hips2fits did not return a FITS file.") from exc

        key = {"hips": hips_id, "size_arcsec": float(size_arcsec), "npix": npix}
        dest = output_path(
            self.name,
            "cutout",
            {**key, "ra": params["ra"], "dec": params["dec"]},
            ".fits",
            coord=coord,
            out_dir=out_dir,
        )
        hdul.writeto(dest, overwrite=True)
        survey_credit = {
            k: record.get(k)
            for k in ("obs_title", "obs_copyright", "obs_copyright_url", "bib_reference")
            if record.get(k)
        }
        return finish_image(
            self,
            dest,
            band=hips_id,
            query={"service": SERVICE_URL, **params},
            service_url=SERVICE_URL,
            release=record.get("obs_title"),
            notes=notes,
            extra={"survey": survey_credit},
            expected=(coord, size_arcsec),
        )

    @staticmethod
    def _pixels(size_arcsec: float, record: dict[str, Any], notes: list[str]) -> int:
        """Pixels per side near the survey's native scale, within [16, 2048]."""
        try:
            native = float(record.get("hips_pixel_scale") or "nan") * 3600.0
        except ValueError:
            native = math.nan
        if not math.isfinite(native) or native <= 0:
            return 256
        npix = math.ceil(size_arcsec / native)
        if npix > MAX_PIXELS:
            notes.append(
                f"Resampled to {MAX_PIXELS} px ({size_arcsec / MAX_PIXELS:.3g} arcsec/px); "
                f"the survey's native scale is {native:.3g} arcsec/px. Ask for a smaller "
                "cutout for full resolution."
            )
        return max(MIN_PIXELS, min(MAX_PIXELS, npix))
