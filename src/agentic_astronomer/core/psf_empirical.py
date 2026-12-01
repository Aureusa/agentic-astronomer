"""Empirical PSF from isolated stars in an image of the field (any survey with cutouts).

1. Cut a field around the position from the archive (``field_arcsec``, capped by the
   archive's maximum cutout size).
2. Find Gaia DR3 stars in the field (RUWE < 1.4) and keep the isolated ones: no Gaia
   neighbour within the star stamp brighter than G + 3 mag. If fewer than 5 stars are
   left, the field is enlarged once (x3, up to the archive's maximum cutout).
3. Measure each star in the image and reject what is not a clean point source: too faint
   (S/N < 30), any NaN or exactly-0 pixel in the core (Euclid saturation), and a
   peak-to-flux ratio far from the median (flat-topped saturated stars, galaxies,
   cosmic rays).
4. Check that the image is linear in flux: -2.5 log10(star flux) against Gaia G must have
   a slope near 1 (0.5-1.6). Display-scaled images fail this (e.g. the CDS HiPS of
   Pan-STARRS stores log-scaled values; DSS plates are photographic) and are refused.
5. Stack the rest with photutils' ePSF builder (oversampled x2 when the image is
   undersampled, FWHM < 3 px) and evaluate it on the native pixel grid.

The result is the effective PSF of *that image* (including the survey's resampling, e.g.
HiPS reprojection), which is what a mock image of that survey must be convolved with.
"""

from __future__ import annotations

import math
import tempfile
import time
import warnings
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales

from agentic_astronomer.core.errors import ArchiveUnavailableError, InvalidQueryError
from agentic_astronomer.core.psf import PSFResult, measure_fwhm, odd_size, save_psf

if TYPE_CHECKING:
    from agentic_astronomer.archives.base import Archive

DEFAULT_FIELD_ARCSEC = 600.0
MIN_STARS = 5
MAX_STARS = 300
MIN_SNR = 30.0
GAIA_ATTEMPTS = 3
ISOLATION_DMAG = 3.0
GAIA_RETRY_WAIT_S = 15.0
LINEAR_SLOPE = (0.5, 1.6)
"""Display-scaled images measured 0.21 (CDS Pan-STARRS HiPS) and 0.34 (DSS2); linear ones
0.93-1.0 in optical bands. Gaia G is a poor proxy far from the optical (2MASS K: 0.65),
hence the wide range."""


def linearity_slope(flux: np.ndarray, gmag: np.ndarray) -> float | None:
    """Slope of -2.5 log10(flux) against Gaia G (1 for a linear image), one 3-sigma clip."""
    ok = (flux > 0) & np.isfinite(gmag)
    if ok.sum() < 4:
        return None
    m, g = -2.5 * np.log10(flux[ok]), gmag[ok]
    slope, icpt = np.polyfit(g, m, 1)
    resid = m - (slope * g + icpt)
    keep = np.abs(resid) < 3 * max(float(np.std(resid)), 1e-6)
    if keep.sum() >= 4:
        slope, _ = np.polyfit(g[keep], m[keep], 1)
    return float(slope)


def gaia_stars(coord: SkyCoord, radius_arcsec: float) -> Table:
    """Gaia DR3 sources (ra, dec, phot_g_mean_mag, ruwe) within ``radius_arcsec``."""
    from agentic_astronomer.archives import get_archive

    icrs = coord.icrs
    ra, dec = float(icrs.ra.deg), float(icrs.dec.deg)
    adql = (
        "SELECT ra, dec, phot_g_mean_mag, ruwe FROM gaiadr3.gaia_source WHERE 1 = CONTAINS("
        f"POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra!r}, {dec!r}, "
        f"{radius_arcsec / 3600.0!r}))"
    )
    last: Exception | None = None
    for attempt in range(GAIA_ATTEMPTS):
        if attempt:
            time.sleep(GAIA_RETRY_WAIT_S * attempt)
        try:
            result = get_archive("gaia").query(adql, max_rows=50000)
            return Table.read(result.path)
        except ArchiveUnavailableError as exc:  # rate limits (HTTP 429), maintenance pages
            last = exc
    assert last is not None
    raise last


def _image(path: Path) -> tuple[np.ndarray, WCS]:
    with fits.open(path) as hdul:
        hdu = next(h for h in hdul if h.is_image and h.data is not None and h.data.ndim >= 2)
        data = np.asarray(hdu.data, dtype=np.float64)
        while data.ndim > 2:
            data = data[0]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            wcs = WCS(hdu.header).celestial
    return data, wcs


def select_stars(
    data: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    stamp: int,
    noise: float,
) -> tuple[np.ndarray, dict[str, int]]:
    """Indices of clean point sources among candidate pixel positions (x, y)."""
    half = stamp // 2
    ny, nx = data.shape
    reasons = {"edge": 0, "bad_pixels": 0, "faint": 0, "shape": 0}
    keep, ratios = [], []
    for i, (xi, yi) in enumerate(zip(x, y, strict=True)):
        cx, cy = int(np.rint(xi)), int(np.rint(yi))
        if cx - half < 0 or cy - half < 0 or cx + half >= nx or cy + half >= ny:
            reasons["edge"] += 1
            continue
        box = data[cy - half : cy + half + 1, cx - half : cx + half + 1]
        core = data[cy - 1 : cy + 2, cx - 1 : cx + 2]
        if not np.all(np.isfinite(box)) or np.any(core == 0):
            reasons["bad_pixels"] += 1
            continue
        flux = float(box.sum())
        snr = flux / (noise * math.sqrt(box.size)) if noise > 0 else math.inf
        if snr < MIN_SNR:
            reasons["faint"] += 1
            continue
        keep.append(i)
        ratios.append(float(core.max()) / flux)
    if not keep:
        return np.array([], dtype=int), reasons
    ratio = np.array(ratios)
    median = float(np.median(ratio))
    good = (ratio > 0.7 * median) & (ratio < 1.5 * median)
    reasons["shape"] = int((~good).sum())
    return np.array(keep)[good], reasons


@dataclass
class _Field:
    data: np.ndarray
    px: np.ndarray
    py: np.ndarray
    gmag: np.ndarray
    chosen: np.ndarray
    stamp: int
    out_size: int
    fwhm_px: float
    reasons: dict[str, int]
    band: str | None
    notes: list[str]
    scale: float
    n_gaia: int


def isolated_stars(
    px: np.ndarray, py: np.ndarray, gmag: np.ndarray, radius_px: float
) -> np.ndarray:
    """True where no Gaia neighbour within ``radius_px`` is brighter than G + ISOLATION_DMAG
    (fainter neighbours add < ~6 % of the star's light)."""
    out = np.ones(len(px), bool)
    for i in range(len(px)):
        d = np.hypot(px - px[i], py - py[i])
        d[i] = np.inf
        near = d < radius_px
        out[i] = not np.any(gmag[near] < gmag[i] + ISOLATION_DMAG)
    return out


def _field_stars(
    archive: Archive,
    coord: SkyCoord,
    band: str | None,
    field: float,
    size_px: int | None,
    sigma_clipped_stats: Any,
) -> _Field:
    """Cut the field, place Gaia stars, size the stamps and select clean isolated stars."""
    with tempfile.TemporaryDirectory() as tmp:
        cut = archive.cutout(coord, field, band=band, out_dir=Path(tmp))
        data, wcs = _image(cut.path)
        cut_band = cut.band
        cut_notes = list(cut.notes)
    scale = float(np.mean(proj_plane_pixel_scales(wcs)) * 3600.0)
    if not wcs.has_celestial or not scale:
        raise ArchiveUnavailableError("The field image has no usable WCS; cannot place stars.")
    _, median, std = sigma_clipped_stats(data[np.isfinite(data)], sigma=3.0)
    data = data - median

    stars = gaia_stars(coord, field / math.sqrt(2))
    if len(stars) == 0:
        raise ArchiveUnavailableError("No Gaia stars in the field; use a larger field_arcsec.")
    ra = np.asarray(stars["ra"], float)
    dec = np.asarray(stars["dec"], float)
    gmag = np.asarray(np.ma.filled(stars["phot_g_mean_mag"], 99), float)
    ruwe = np.asarray(np.ma.filled(stars["ruwe"], 99), float)
    px, py = (np.asarray(v, float) for v in wcs.world_to_pixel(SkyCoord(ra, dec, unit="deg")))

    # First pass: FWHM from the brightest well-behaved stars, to size the stamps.
    probe_idx, _ = select_stars(data, px, py, 21, float(std))
    order = probe_idx[np.argsort(gmag[probe_idx])][:30]
    fwhms = []
    for i in order:
        cx, cy = int(np.rint(px[i])), int(np.rint(py[i]))
        value = measure_fwhm(data[cy - 10 : cy + 11, cx - 10 : cx + 11], 1.0)
        if value is not None:
            fwhms.append(value)
    fwhm_px = float(np.median(fwhms)) if fwhms else 3.0
    stamp = odd_size(int(np.clip(round(12 * fwhm_px), 21, 101)))
    out_size = odd_size(size_px, default=stamp)

    isolated = isolated_stars(px, py, gmag, (stamp / 2) * math.sqrt(2))
    cand = np.flatnonzero(isolated & (ruwe < 1.4) & np.isfinite(px) & np.isfinite(py))
    good, reasons = select_stars(data, px[cand], py[cand], stamp, float(std))
    chosen = cand[good]
    chosen = chosen[np.argsort(gmag[chosen])][:MAX_STARS]
    return _Field(
        data,
        px,
        py,
        gmag,
        chosen,
        stamp,
        out_size,
        fwhm_px,
        reasons,
        cut_band,
        cut_notes,
        scale,
        len(stars),
    )


def empirical_psf(
    archive: Archive,
    coord: SkyCoord,
    *,
    band: str | None = None,
    size_px: int | None = None,
    field_arcsec: float | None = None,
    out_dir: str | Path | None = None,
) -> PSFResult:
    """Build the PSF of ``archive``'s ``band`` images at ``coord`` from Gaia stars."""
    from photutils.psf import EPSFBuilder, extract_stars

    try:
        from astropy.nddata import NDData
        from astropy.stats import sigma_clipped_stats
    except ImportError as exc:  # pragma: no cover
        raise InvalidQueryError(str(exc)) from exc

    cap = float(getattr(archive, "max_cutout_arcsec", DEFAULT_FIELD_ARCSEC) or DEFAULT_FIELD_ARCSEC)
    field = min(field_arcsec or DEFAULT_FIELD_ARCSEC, cap)
    fields = [field] if field_arcsec else sorted({field, min(3 * field, cap)})
    for attempt, field in enumerate(fields):
        f = _field_stars(archive, coord, band, field, size_px, sigma_clipped_stats)
        if len(f.chosen) >= MIN_STARS or attempt == len(fields) - 1:
            break
    data, px, py, gmag, chosen = f.data, f.px, f.py, f.gmag, f.chosen
    stamp, out_size, fwhm_px, reasons = f.stamp, f.out_size, f.fwhm_px, f.reasons
    cut_band, cut_notes, scale = f.band, f.notes, f.scale
    if len(chosen) < MIN_STARS:
        raise ArchiveUnavailableError(
            f'Only {len(chosen)} clean isolated stars in a {field:g}" field '
            f"({f.n_gaia} Gaia sources; rejected: {reasons}); need {MIN_STARS}. Try a larger "
            "field_arcsec, another band, or method='model' where the survey has a PSF model."
        )
    h = stamp // 2
    fluxes = np.array(
        [
            data[
                int(np.rint(py[i])) - h : int(np.rint(py[i])) + h + 1,
                int(np.rint(px[i])) - h : int(np.rint(px[i])) + h + 1,
            ].sum()
            for i in chosen
        ]
    )
    slope = linearity_slope(fluxes, gmag[chosen])
    if slope is not None and not LINEAR_SLOPE[0] <= slope <= LINEAR_SLOPE[1]:
        raise ArchiveUnavailableError(
            f"The {archive.name} {band or ''} image is not linear in flux (star magnitudes "
            f"scale with Gaia G with slope {slope:.2f}, not 1): its pixel values are display-"
            "scaled (e.g. log/asinh HiPS tiles, photographic plates), so no PSF can be built "
            "from it. Use an archive with calibrated images of this survey (e.g. 'panstarrs' "
            "or 'legacysurvey' instead of hips2fits PanSTARRS)."
        )
    oversampling = 2 if fwhm_px < 3 else 1
    catalog = Table({"x": px[chosen], "y": py[chosen]})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        star_stamps = extract_stars(NDData(data), catalog, size=(stamp, stamp))
        builder = EPSFBuilder(oversampling=oversampling, maxiters=10, progress_bar=False)
        built = builder(star_stamps)
    epsf: Any = getattr(built, "epsf", built)
    half = out_size // 2
    yy, xx = np.mgrid[-half : half + 1, -half : half + 1].astype(float)
    image = np.asarray(epsf.evaluate(xx, yy, 1.0, 0.0, 0.0), dtype=np.float64)

    g_used = gmag[chosen]
    notes = [
        *cut_notes,
        f"Empirical PSF from {len(chosen)} isolated Gaia stars (G {g_used.min():.1f}-"
        f'{g_used.max():.1f}) in a {field:g}" {cut_band or ""} cutout; linearity slope '
        f"{'n/a' if slope is None else format(slope, '.2f')} (1 = linear); "
        f"ePSF oversampling {oversampling}. Rejected candidates: {reasons}.",
    ]
    result = save_psf(
        image,
        archive=archive.name,
        citation=archive.citation() + " This work used Gaia DR3 (ESA) and photutils.",
        pixel_scale_arcsec=scale,
        kind="empirical",
        source=f"{len(chosen)} Gaia stars in a {archive.name} {cut_band or ''} image",
        band=cut_band or band,
        coord=coord,
        size_px=out_size,
        query={
            "ra_deg": float(coord.icrs.ra.deg),
            "dec_deg": float(coord.icrs.dec.deg),
            "band": band,
            "method": "empirical",
            "field_arcsec": field,
        },
        release=getattr(archive, "release", None),
        notes=notes,
        extra={
            "empirical": {
                "n_stars": len(chosen),
                "g_range": [round(float(g_used.min()), 2), round(float(g_used.max()), 2)],
                "stamp_px": stamp,
                "oversampling": oversampling,
                "rejected": reasons,
                "linearity_slope": None if slope is None else round(slope, 3),
                "field_arcsec": field,
            }
        },
        out_dir=out_dir,
    )
    return replace(result, extra={**result.extra, "n_stars": len(chosen)})
