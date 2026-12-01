"""Pan-STARRS1 (PS1 DR2) image cutouts from the STScI PS1 image service.

Calibrated stack images (``type=stack``), not display-scaled HiPS tiles, so they can be
used for photometry and to build PSFs. Two HTTP calls: ``ps1filenames.py`` finds the sky
cell file for the position and filter, ``fitscut.cgi`` cuts it (0.25"/px, linear counts,
zero point ``25 + 2.5 log10(EXPTIME)``, as written by the service). Dec > -30 deg.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
from typing import Any

import requests
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table

from agentic_astronomer.archives._common import finish_image
from agentic_astronomer.archives.base import Archive, ArchiveStatus, Capability
from agentic_astronomer.archives.registry import register
from agentic_astronomer.core.coverage import Coverage, DecRange
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.output import output_path
from agentic_astronomer.core.results import ImageResult

FILENAMES_URL = "https://ps1images.stsci.edu/cgi-bin/ps1filenames.py"
FITSCUT_URL = "https://ps1images.stsci.edu/cgi-bin/fitscut.cgi"
PIXEL_ARCSEC = 0.25
MAX_SIZE_ARCSEC = 600.0
BANDS = ("g", "r", "i", "z", "y")
_COVERAGE = DecRange(-30.0, 90.0, "Pan-STARRS1 3pi survey: Dec > -30 deg")


@register
class PanSTARRS(Archive):
    name = "panstarrs"
    title = "Pan-STARRS1 DR2 images (STScI)"
    description = (
        'Calibrated Pan-STARRS1 stack images in g, r, i, z, y (0.25"/px, linear counts), '
        "sky north of Dec -30. Use these rather than the HiPS tiles in hips2fits for "
        "photometry or PSFs (method='empirical')."
    )
    capabilities = frozenset({Capability.CUTOUT, Capability.PSF})
    bands = BANDS
    max_cutout_arcsec = MAX_SIZE_ARCSEC

    def __init__(self, session: Any = None) -> None:
        self._http = session or requests

    def coverage(self) -> Coverage:
        return _COVERAGE

    def citation(self) -> str:
        return (
            "The Pan-STARRS1 Surveys (PS1) and the PS1 public science archive have been made "
            "possible through contributions by the Institute for Astronomy, the University of "
            "Hawaii, the Pan-STARRS Project Office, the Max-Planck Society and its "
            "participating institutes, ... (full text: "
            "https://panstarrs.stsci.edu/#acknowledgment). Cite Chambers et al. 2016 "
            "(arXiv:1612.05560) and Flewelling et al. 2020 (ApJS 251, 7)."
        )

    def status(self) -> ArchiveStatus:
        try:
            r = self._http.get(
                FILENAMES_URL, params={"ra": 0, "dec": 0, "filters": "r"}, timeout=30
            )
            ok = r.status_code == 200 and "filename" in r.text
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
        filt = (band or "r").strip().lower().removeprefix("ps1-").removeprefix("panstarrs-")
        if filt not in BANDS:
            raise InvalidQueryError(f"Pan-STARRS band must be one of {', '.join(BANDS)}.")
        if not 0 < size_arcsec <= MAX_SIZE_ARCSEC:
            raise InvalidQueryError(
                f"size_arcsec must be > 0 and <= {MAX_SIZE_ARCSEC:g}, got {size_arcsec:g}."
            )
        notes = list(self._require_coverage(coord))
        icrs = coord.icrs
        ra, dec = float(icrs.ra.deg), float(icrs.dec.deg)
        try:
            listing = self._http.get(
                FILENAMES_URL,
                params={"ra": ra, "dec": dec, "filters": filt, "type": "stack"},
                timeout=60,
            )
            listing.raise_for_status()
            table = Table.read(listing.text, format="ascii")
            if len(table) == 0:
                raise ArchiveUnavailableError(f"No Pan-STARRS {filt} stack covers this position.")
            filename = str(table["filename"][0])
            npix = math.ceil(size_arcsec / PIXEL_ARCSEC)
            params = {"ra": ra, "dec": dec, "size": npix, "format": "fits", "red": filename}
            response = self._http.get(FITSCUT_URL, params=params, timeout=180)
            response.raise_for_status()
            hdul = fits.open(io.BytesIO(response.content))
        except requests.RequestException as exc:
            raise ArchiveUnavailableError(
                f"Pan-STARRS image service failed ({type(exc).__name__}: "
                f"{short_message(exc)}). Try again later."
            ) from exc
        except OSError as exc:
            raise ArchiveUnavailableError("Pan-STARRS did not return a FITS file.") from exc
        dest = output_path(
            self.name,
            f"cutout_{filt}",
            {"size": size_arcsec, "file": filename},
            ".fits",
            coord=coord,
            out_dir=out_dir,
        )
        hdul.writeto(dest, overwrite=True)
        return finish_image(
            self,
            dest,
            band=filt,
            query={"service": FITSCUT_URL, **params},
            service_url=FITSCUT_URL,
            release="PS1 DR2",
            notes=notes,
            extra={"skycell_file": filename},
            expected=(coord, size_arcsec),
        )
