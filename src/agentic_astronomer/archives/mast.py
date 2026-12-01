"""MAST (STScI): observation/product search and downloads, plus TESS and HST cutouts.

- ``search_products``: observations near a position (HST, JWST, TESS, GALEX, ...), with
  optional filters such as ``{"obs_collection": "JWST", "dataproduct_type": "image"}``.
- ``download_product``: an ``obsid`` (its minimum recommended science products) or
  ``"<obsid>/<productFilename>"`` (one file). The total size is checked first.
- ``cutout``: ``band="TESS"`` / ``"TESS:<sector>"`` (TESScut target pixel file) or
  ``band="HST:<filter>"`` (HAPcut, Hubble Advanced Products mosaics).

Uses astroquery.mast. A MAST API token is optional (only for proprietary data).
"""

from __future__ import annotations

import math
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table, unique

from agentic_astronomer.archives._common import (
    finish_image,
    save_table,
    validate_radius,
)
from agentic_astronomer.archives.base import Archive, ArchiveStatus, Capability
from agentic_astronomer.archives.registry import register
from agentic_astronomer.core.auth import AuthMethod, Credentials
from agentic_astronomer.core.coverage import Coverage, PointedCoverage
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    ArchiveUnavailableError,
    InvalidQueryError,
    OutsideCoverageError,
    short_message,
)
from agentic_astronomer.core.limits import DEFAULT_MAX_DOWNLOAD_MB, DEFAULT_MAX_ROWS
from agentic_astronomer.core.output import output_dir, output_path
from agentic_astronomer.core.provenance import Provenance, write_provenance
from agentic_astronomer.core.psf import PSFResult, save_psf
from agentic_astronomer.core.results import DownloadResult, ImageResult, TableResult, image_stats

SERVICE_URL = "https://mast.stsci.edu"
TESS_PIXEL_ARCSEC = 21.0
HAP_PIXEL_ARCSEC = 0.04
MAX_TESS_PIXELS = 100
MAX_HST_CUTOUT_ARCSEC = 60.0
_FILTER_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COVERAGE = PointedCoverage(
    "pointed observations (HST, JWST, TESS, GALEX, Swift, ...); TESS covers most of the sky"
)


def _parse_band(band: str | None) -> tuple[str, str | None]:
    """'TESS' / 'TESS:57' / 'HST:F814W' -> (mission, detail)."""
    text = (band or "").strip()
    mission, _, detail = text.partition(":")
    mission = mission.upper()
    if mission == "TESS":
        if detail and not detail.isdigit():
            raise InvalidQueryError(f"TESS sector must be a number, got {detail!r}.")
        return "TESS", detail or None
    if mission == "HST":
        return "HST", detail.upper() or None
    raise InvalidQueryError(
        "MAST cutouts need band='TESS', 'TESS:<sector>' (e.g. 'TESS:57'), 'HST' (best "
        "available filter) or 'HST:<filter>' (e.g. 'HST:F814W')."
    )


HST_FILTER_PREFERENCE = (
    "F814W",
    "F606W",
    "F555W",
    "F475W",
    "F435W",
    "F160W",
    "F125W",
    "F110W",
    "F336W",
    "F275W",
    "F225W",
)
"""Filter used for band='HST' when several are available (broad optical first)."""


@register
class Mast(Archive):
    name = "mast"
    title = "MAST (STScI)"
    description = (
        "Mikulski Archive for Space Telescopes: search HST, JWST, TESS, GALEX, ... "
        "observations near a position and download their products (size-checked); TESS "
        "(TESScut) and HST (HAPcut) cutouts."
    )
    capabilities = frozenset({Capability.PRODUCTS, Capability.CUTOUT, Capability.PSF})
    bands = ("TESS", "TESS:<sector>", "HST:<filter>", "JWST:<filter> (PSF only)")
    service_url = SERVICE_URL

    auth_method = AuthMethod.TOKEN
    auth_required = False
    auth_host = "mast.stsci.edu"
    auth_signup_url = "https://auth.mast.stsci.edu/token"

    def __init__(
        self, *, observations: Any = None, tesscut: Any = None, hapcut: Any = None
    ) -> None:
        self._observations = observations
        self._tesscut = tesscut
        self._hapcut = hapcut

    # astroquery clients, created on first use

    @property
    def observations(self) -> Any:
        if self._observations is None:
            from astroquery.mast import Observations

            self._observations = Observations
        return self._observations

    @property
    def tesscut(self) -> Any:
        if self._tesscut is None:
            from astroquery.mast import Tesscut

            self._tesscut = Tesscut
        return self._tesscut

    @property
    def hapcut(self) -> Any:
        if self._hapcut is None:
            from astroquery.mast import Hapcut

            self._hapcut = Hapcut
        return self._hapcut

    def coverage(self) -> Coverage:
        return _COVERAGE

    def citation(self) -> str:
        return (
            "This work is based on observations obtained from the Mikulski Archive for Space "
            "Telescopes (MAST) at the Space Telescope Science Institute, which is operated by "
            "the Association of Universities for Research in Astronomy, Inc., under NASA "
            "contract NAS5-26555. Cite the DOI of each MAST dataset used "
            "(https://archive.stsci.edu/publishing/data-citations)."
        )

    def _login(self, credentials: Credentials) -> None:
        self.observations.login(token=credentials.token)  # raises LoginError if invalid

    def _logout(self) -> None:
        self.observations.logout()

    def status(self) -> ArchiveStatus:
        try:
            missions = self.observations.list_missions()
            return ArchiveStatus(self.name, True, f"available ({len(missions)} collections)")
        except Exception as exc:
            return ArchiveStatus(
                self.name, False, f"MAST unavailable ({type(exc).__name__}: {short_message(exc)})"
            )

    def _call(self, what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Call astroquery, turning its exceptions into actionable ones."""
        from astroquery.exceptions import InvalidQueryError as AQInvalidQuery

        try:
            return fn(*args, **kwargs)
        except AgenticAstronomerError:
            raise
        except (AQInvalidQuery, ValueError) as exc:
            raise InvalidQueryError(f"MAST rejected the {what}: {short_message(exc, 300)}") from exc
        except Exception as exc:
            raise ArchiveUnavailableError(
                f"MAST {what} failed ({type(exc).__name__}: {short_message(exc)}). "
                "Try again later or check archive_status('mast')."
            ) from exc

    # Products

    def search_products(
        self,
        coord: SkyCoord,
        radius_arcsec: float,
        *,
        filters: dict[str, Any] | None = None,
        max_rows: int = DEFAULT_MAX_ROWS,
        out_dir: Path | None = None,
    ) -> TableResult:
        radius = validate_radius(radius_arcsec)
        filters = dict(filters or {})
        bad = [k for k in filters if not _FILTER_KEY.match(k)]
        if bad:
            raise InvalidQueryError(f"Invalid filter name(s) {bad}.")
        self.ensure_login()
        icrs = coord.icrs
        if filters:
            table = self._call(
                "observation search",
                self.observations.query_criteria,
                coordinates=icrs,
                radius=radius * u.arcsec,
                **filters,
            )
        else:
            table = self._call(
                "observation search", self.observations.query_region, icrs, radius=radius * u.arcsec
            )
        if "distance" in table.colnames and len(table):
            table.sort("distance")
        if "obsid" in table.colnames:
            table["product_id"] = [str(v) for v in table["obsid"]]
        params = {
            "ra_deg": float(icrs.ra.deg),
            "dec_deg": float(icrs.dec.deg),
            "radius_arcsec": radius,
            "filters": filters,
            "max_rows": max_rows,
        }
        notes = []
        if len(table):
            notes.append(
                "Download with download_product(product_id) for an observation's recommended "
                "science files, or '<product_id>/<productFilename>' for one file."
            )
        return save_table(
            self,
            table,
            kind="observations",
            params=params,
            query={"service": "astroquery.mast.Observations", **params},
            max_rows=max_rows,
            coord=coord,
            out_dir=out_dir,
            service_url=SERVICE_URL,
            notes=notes,
        )

    def _select_products(self, product_id: str) -> tuple[str, Table]:
        obsid, _, filename = product_id.strip().partition("/")
        if not obsid.isdigit():
            raise InvalidQueryError(
                f"Unknown product ID {product_id!r}: use an obsid from search_products "
                "(e.g. '2003520266') or '<obsid>/<productFilename>'."
            )
        products = self._call("product list", self.observations.get_product_list, obsid)
        if len(products) == 0:
            raise InvalidQueryError(
                f"Observation {obsid} has no products in MAST yet (it may be planned, "
                "proprietary or still being processed). Pick another observation."
            )
        if filename:
            chosen = products[products["productFilename"] == filename]
            if len(chosen) == 0:
                names = ", ".join(sorted(set(products["productFilename"]))[:10])
                raise InvalidQueryError(
                    f"Observation {obsid} has no file {filename!r}. Files include: {names}"
                )
        else:
            chosen = self.observations.filter_products(products, mrp_only=True)
            if len(chosen) == 0:
                chosen = self.observations.filter_products(products, productType="SCIENCE")
            if len(chosen) == 0:
                raise InvalidQueryError(
                    f"Observation {obsid} has no science products; pick a file with "
                    "'<obsid>/<productFilename>'."
                )
        return obsid, unique(chosen, keys="dataURI")

    def download_product(
        self,
        product_id: str,
        *,
        max_mb: float = DEFAULT_MAX_DOWNLOAD_MB,
        out_dir: Path | None = None,
    ) -> DownloadResult:
        obsid, chosen = self._select_products(product_id)
        sizes = np.ma.filled(np.ma.asarray(chosen["size"], dtype=float), np.nan)
        notes = []
        if np.isnan(sizes).any():
            notes.append("Some product sizes were unknown before download.")
        total_mb = float(np.nansum(sizes)) / 1e6
        if total_mb > max_mb:
            biggest = chosen[int(np.nanargmax(sizes))]
            raise InvalidQueryError(
                f"{product_id}: {len(chosen)} file(s), {total_mb:.1f} MB > max_mb={max_mb:g}. "
                f"Raise max_mb, or download one file with '{obsid}/<productFilename>' "
                f"(largest: {biggest['productFilename']}, {float(biggest['size']) / 1e6:.1f} MB)."
            )
        self.ensure_login()
        dest_dir = output_dir(out_dir) / self.name / obsid
        dest_dir.mkdir(parents=True, exist_ok=True)
        files: list[Path] = []
        with tempfile.TemporaryDirectory(dir=dest_dir) as tmp:
            manifest = self._call(
                "download",
                self.observations.download_products,
                chosen,
                download_dir=tmp,
                flat=True,
                cache=False,
                verbose=False,
            )
            failed = [str(r["Local Path"]) for r in manifest if r["Status"] != "COMPLETE"]
            if failed:
                raise ArchiveUnavailableError(
                    f"MAST download incomplete for {len(failed)} file(s): {failed[:3]}. "
                    "Try again later."
                )
            for row in manifest:
                src = Path(str(row["Local Path"]))
                target = dest_dir / src.name
                shutil.move(str(src), target)
                files.append(target)
        actual_mb = sum(f.stat().st_size for f in files) / 1e6
        prov = Provenance(
            archive=self.name,
            query={"product_id": product_id, "dataURIs": [str(d) for d in chosen["dataURI"]]},
            service_url=SERVICE_URL,
            citation=self.citation(),
            extra={"obsid": obsid, "notes": notes},
        )
        prov_path = None
        for f in files:
            prov_path = write_provenance(f, prov)
        return DownloadResult(
            files=tuple(files),
            total_mb=actual_mb,
            product_id=product_id,
            archive=self.name,
            provenance_path=prov_path,
            notes=tuple(notes),
        )

    # Cutouts

    def cutout(
        self,
        coord: SkyCoord,
        size_arcsec: float,
        *,
        band: str | None = None,
        out_dir: Path | None = None,
    ) -> ImageResult:
        mission, detail = _parse_band(band)
        if size_arcsec <= 0:
            raise InvalidQueryError(f"size_arcsec must be > 0, got {size_arcsec:g}.")
        if mission == "TESS":
            return self._tess_cutout(coord, size_arcsec, detail, out_dir)
        return self._hst_cutout(coord, size_arcsec, detail, out_dir)

    def psf(
        self,
        coord: SkyCoord,
        *,
        band: str | None = None,
        size_px: int | None = None,
        method: str = "auto",
        out_dir: Path | None = None,
    ) -> PSFResult:
        """HST / JWST PSF from STScI's empirical PSF library (band 'HST:F814W',
        'HST:WFC3IR:F160W', 'JWST:F200W', 'JWST:NRCB1:F200W', 'JWST:MIRI:F770W', ...).

        The library PSF is for a detector position, not a sky position: the grid point
        nearest the detector centre is used (the notes say which). Native pixels, 25 x 25
        px at most (larger ``size_px`` is zero-padded). ``method='empirical'`` builds it
        from stars in a HAPcut image instead (HST only, small fields)."""
        if method == "empirical":
            return super().psf(coord, band=band, size_px=size_px, method=method, out_dir=out_dir)
        if method not in ("auto", "model"):
            raise InvalidQueryError("method must be 'auto', 'model' or 'empirical'.")
        from agentic_astronomer.archives.clients import stdpsf
        from agentic_astronomer.core.cache import default_cache_dir

        mission, instrument, detector, filt = parse_psf_band(band)
        try:
            entries = stdpsf.list_library()
            entry = stdpsf.choose(entries, mission, filt, instrument, detector)
            path = stdpsf.download(entry, default_cache_dir() / "stdpsf")
            image, grid_xy, k = stdpsf.native_psf(path)
        except LookupError as exc:
            raise InvalidQueryError(str(exc)) from exc
        except (OSError, ValueError) as exc:
            raise ArchiveUnavailableError(
                f"Could not get the {mission} PSF library file ({type(exc).__name__}: "
                f"{short_message(exc)}). Try again later."
            ) from exc
        parts = [mission, entry.instrument, entry.detector, entry.filter]
        label = ":".join(p for p in parts if p)
        notes = [
            f"Library PSF {entry.url.rsplit('/', 1)[1]}, grid point {k} at detector pixel "
            f"{grid_xy} (nearest the detector centre); 4x supersampled in the file, native "
            "pixels here. PSFs vary across the detector and with time (focus, breathing)."
        ]
        return save_psf(
            image,
            archive=self.name,
            citation=self.citation() + " " + stdpsf.CITATION[mission],
            pixel_scale_arcsec=entry.pixel_scale_arcsec,
            kind="library",
            source=f"STScI empirical PSF library ({label})",
            band=label,
            coord=coord,
            size_px=size_px or 25,
            query={"band": label, "library_url": entry.url, "grid_index": k},
            service_url=entry.url,
            release=f"STDPSF {entry.variant}".strip(),
            notes=notes,
            extra={"library": {"url": entry.url, "grid_xy": list(grid_xy), "index": k}},
            out_dir=out_dir,
        )

    def _tess_cutout(
        self, coord: SkyCoord, size_arcsec: float, sector: str | None, out_dir: Path | None
    ) -> ImageResult:
        npix = max(3, math.ceil(size_arcsec / TESS_PIXEL_ARCSEC))
        if npix > MAX_TESS_PIXELS:
            raise InvalidQueryError(
                f"TESS cutouts are limited to {MAX_TESS_PIXELS} px "
                f"({MAX_TESS_PIXELS * TESS_PIXEL_ARCSEC:g} arcsec); got {size_arcsec:g} arcsec."
            )
        icrs = coord.icrs
        sectors = self._call("TESS sector lookup", self.tesscut.get_sectors, coordinates=icrs)
        available = [int(s) for s in sectors["sector"]] if len(sectors) else []
        if not available:
            raise OutsideCoverageError(
                f"mast: TESS has not observed (RA, Dec) = ({icrs.ra.deg:.5f}, "
                f"{icrs.dec.deg:+.5f}) in any sector."
            )
        notes = []
        if sector is None:
            chosen = max(available)
            if len(available) > 1:
                notes.append(
                    f"Used the latest sector, {chosen}. Other sectors: "
                    f"{sorted(set(available) - {chosen})} (band='TESS:<sector>')."
                )
        else:
            chosen = int(sector)
            if chosen not in available:
                raise OutsideCoverageError(
                    f"mast: TESS sector {chosen} does not cover this position; "
                    f"sectors that do: {sorted(available)}."
                )
        params = {
            "ra_deg": float(icrs.ra.deg),
            "dec_deg": float(icrs.dec.deg),
            "size_px": npix,
            "sector": chosen,
        }
        dest = output_path(
            self.name, f"tesscut_s{chosen}", params, ".fits", coord=coord, out_dir=out_dir
        )
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            manifest = self._call(
                "TESScut download",
                self.tesscut.download_cutouts,
                coordinates=icrs,
                size=npix,
                sector=chosen,
                path=tmp,
            )
            if manifest is None or len(manifest) == 0:
                raise ArchiveUnavailableError("TESScut returned no file. Try again later.")
            shutil.move(str(manifest["Local Path"][0]), dest)
        result = _tpf_result(dest, f"TESS:{chosen}", self.name)
        prov = Provenance(
            archive=self.name,
            query={"service": "astroquery.mast.Tesscut.download_cutouts", **params},
            service_url=f"{SERVICE_URL}/tesscut/",
            release=f"TESS sector {chosen}",
            citation=self.citation(),
        )
        return _with_provenance(result, write_provenance(dest, prov), notes)

    def _hst_cutout(
        self, coord: SkyCoord, size_arcsec: float, filt: str | None, out_dir: Path | None
    ) -> ImageResult:
        if size_arcsec > MAX_HST_CUTOUT_ARCSEC:
            raise InvalidQueryError(
                f"HST cutouts are limited to {MAX_HST_CUTOUT_ARCSEC:g} arcsec here "
                f"(HAPcut returns one file per filter); got {size_arcsec:g}."
            )
        npix = max(10, math.ceil(size_arcsec / HAP_PIXEL_ARCSEC))
        icrs = coord.icrs
        work_dir = output_dir(out_dir) / self.name
        work_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
            # HAPcut does not create its output directory; tmp exists.
            manifest = self._call(
                "HAPcut download", self.hapcut.download_cutouts, icrs, size=npix, path=tmp
            )
            paths = [Path(str(p)) for p in (manifest["Local Path"] if manifest is not None else [])]
            if not paths:
                raise OutsideCoverageError(
                    f"mast: no Hubble Advanced Products cover (RA, Dec) = "
                    f"({icrs.ra.deg:.5f}, {icrs.dec.deg:+.5f})."
                )
            by_filter = {_hap_filter(p): p for p in paths}
            if filt is None:
                preferred = [f for f in HST_FILTER_PREFERENCE if f in by_filter]
                filt = preferred[0] if preferred else sorted(by_filter)[0]
            if filt not in by_filter:
                raise InvalidQueryError(
                    f"No HST {filt} data here. Available: "
                    f"{', '.join(sorted(by_filter))} (band='HST:<filter>')."
                )
            chosen = by_filter[filt]
            params = {
                "ra_deg": float(icrs.ra.deg),
                "dec_deg": float(icrs.dec.deg),
                "size_px": npix,
                "filter": filt,
            }
            dest = output_path(
                self.name, f"hapcut_{filt}", params, ".fits", coord=coord, out_dir=out_dir
            )
            shutil.move(str(chosen), dest)
        notes = []
        others = sorted(set(by_filter) - {filt})
        if others:
            notes.append(f"Also available here: {', '.join(others)}.")
        notes.append(f"From HAP product {chosen.name}.")
        return finish_image(
            self,
            dest,
            band=f"HST:{filt}",
            query={"service": "astroquery.mast.Hapcut.download_cutouts", **params},
            service_url=f"{SERVICE_URL}/hapcut/",
            release="Hubble Advanced Products (HAP)",
            notes=notes,
            expected=(coord, size_arcsec),
        )


def parse_psf_band(band: str | None) -> tuple[str, str | None, str | None, str]:
    """'HST:F814W' / 'HST:WFC3IR:F160W' / 'JWST:F200W' / 'JWST:NRCB1:F200W' /
    'JWST:MIRI:F770W' -> (mission, instrument, detector, filter)."""
    parts = [p.strip().upper() for p in (band or "").split(":") if p.strip()]
    if len(parts) < 2 or parts[0] not in ("HST", "JWST"):
        raise InvalidQueryError(
            "MAST PSFs need band='HST:<filter>' or 'JWST:<filter>', optionally with the "
            "instrument or NIRCam detector: 'HST:WFC3IR:F160W', 'HST:ACSWFC:F814W', "
            "'JWST:NIRCAM:F200W', 'JWST:NRCB1:F200W', 'JWST:MIRI:F770W', 'JWST:NIRISS:F150W'."
        )
    mission, filt = parts[0], parts[-1]
    instrument = detector = None
    if len(parts) == 3:
        if parts[1].startswith("NRC"):
            instrument, detector = "NIRCAM", parts[1]
        else:
            instrument = parts[1].replace("/", "").replace("-", "")
    if mission == "JWST" and instrument is None:
        instrument = "NIRCAM"
    return mission, instrument, detector, filt


def _hap_filter(path: Path) -> str:
    """'hst_cutout_skycell-..._acs_wfc_f814w.fits' -> 'F814W'."""
    return path.stem.rsplit("_", 1)[-1].upper()


def _tpf_result(path: Path, band: str, archive: str) -> ImageResult:
    """Summarise a TESS target pixel file: (time, y, x) cube; stats of the median image."""
    with fits.open(path, memmap=False) as hdul:
        flux = np.asarray(hdul["PIXELS"].data["FLUX"], dtype=float)
        aperture_header = hdul["APERTURE"].header
    with np.errstate(all="ignore"):
        median_image = np.nanmedian(flux, axis=0) if flux.size else flux
    from agentic_astronomer.core.results import _wcs_center_and_scale

    center, scale = _wcs_center_and_scale(aperture_header, median_image.shape)
    return ImageResult(
        path=path,
        shape=tuple(int(n) for n in flux.shape),
        band=band,
        wcs_center=center,
        pixel_scale_arcsec=scale,
        stats=image_stats(median_image),
        archive=archive,
    )


def _with_provenance(result: ImageResult, prov: Path, notes: list[str]) -> ImageResult:
    from dataclasses import replace

    return replace(
        result,
        provenance_path=prov,
        notes=(*notes, "Target pixel file: shape is (time, y, x); stats are of the median image."),
    )
