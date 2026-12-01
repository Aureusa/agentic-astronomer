"""Small helpers for the validation notebooks: display and checks of what agents produced.

Everything here reads files (FITS, provenance sidecars, manifests); nothing calls an
archive. The notebooks call the library directly when they need new data.
"""

from __future__ import annotations

import csv
import json
import warnings
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.visualization import AsinhStretch, ImageNormalize, LogStretch, PercentileInterval
from astropy.wcs import WCS

from agentic_astronomer.core.psf import measure_fwhm
from agentic_astronomer.core.results import ImageResult

plt.rcParams.update({"figure.dpi": 110, "font.size": 9, "image.origin": "lower"})


# --- reading -------------------------------------------------------------------------------


def image_data(path: str | Path) -> np.ndarray:
    with fits.open(path) as hdul:
        hdu = next(h for h in hdul if h.is_image and h.data is not None)
        data = np.asarray(hdu.data, dtype=float)
    while data.ndim > 2:
        data = data[0]
    return data


def provenance(path: str | Path) -> dict[str, Any]:
    side = Path(str(path) + ".provenance.json")
    return json.loads(side.read_text()) if side.exists() else {}


def manifest(folder: str | Path) -> pd.DataFrame:
    with open(Path(folder) / "manifest.csv", newline="") as fh:
        return pd.DataFrame(list(csv.DictReader(fh)))


# --- display -------------------------------------------------------------------------------


def show_images(
    paths: Sequence[str | Path],
    titles: Sequence[str] | None = None,
    *,
    ncols: int = 6,
    stretch: str = "asinh",
    size: float = 1.8,
    suptitle: str | None = None,
) -> None:
    """Grid of images, each with its own percentile/asinh (or log) normalisation."""
    paths = list(paths)
    n = max(1, len(paths))
    ncols = min(ncols, n)
    nrows = int(np.ceil(n / ncols))
    fig, axes = plt.subplots(
        nrows, ncols, figsize=(size * ncols, size * nrows + 0.3), squeeze=False
    )
    for ax in axes.ravel():
        ax.axis("off")
    for i, path in enumerate(paths):
        ax = axes.ravel()[i]
        data = image_data(path)
        finite = data[np.isfinite(data)]
        if finite.size:
            norm = ImageNormalize(
                finite,
                interval=PercentileInterval(99.5),
                stretch=LogStretch(1000) if stretch == "log" else AsinhStretch(0.05),
            )
            ax.imshow(np.nan_to_num(data, nan=np.nanmin(finite)), cmap="gray", norm=norm)
        label = titles[i] if titles else Path(path).stem
        ax.set_title(label[:28], fontsize=7)
    if suptitle:
        fig.suptitle(suptitle, x=0.01, ha="left", fontsize=10)
    fig.tight_layout()
    plt.show()


def show_psfs(paths: Sequence[str | Path], titles: Sequence[str] | None = None, **kw: Any) -> None:
    show_images(paths, titles, stretch="log", **kw)


# --- cutout checks -------------------------------------------------------------------------


def check_cutouts(folder: str | Path, pattern: str = "*.fits") -> pd.DataFrame:
    """Per FITS file: shape, pixel scale, WCS centre vs the requested position (from the
    provenance sidecar), NaN fraction, image kind. ``offset_arcsec`` > ~1 is a problem."""
    rows = []
    for path in sorted(Path(folder).rglob(pattern)):
        if path.name.endswith(".provenance.json"):
            continue
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = ImageResult.from_fits(path)
        except Exception:
            continue
        query = provenance(path).get("query", {})
        row: dict[str, Any] = {
            "file": path.name,
            "archive": provenance(path).get("archive"),
            "band": result.band
            or (query.get("band") or query.get("hips") if isinstance(query, dict) else None),
            "shape": "x".join(map(str, result.shape[-2:])),
            "pixel_scale": result.pixel_scale_arcsec,
            "nan_fraction": result.stats.get("nan_fraction"),
            "image_kind": query.get("image_kind", "") if isinstance(query, dict) else "",
            "offset_arcsec": np.nan,
        }
        ra = query.get("ra_deg", query.get("ra")) if isinstance(query, dict) else None
        dec = query.get("dec_deg", query.get("dec")) if isinstance(query, dict) else None
        if ra is not None and dec is not None and result.wcs_center:
            want = SkyCoord(float(ra) * u.deg, float(dec) * u.deg)
            got = SkyCoord(result.wcs_center[0] * u.deg, result.wcs_center[1] * u.deg)
            row["offset_arcsec"] = float(want.separation(got).arcsec)
        rows.append(row)
    return pd.DataFrame(rows)


# --- PSFs ----------------------------------------------------------------------------------


def psf_table(paths: Sequence[str | Path]) -> pd.DataFrame:
    """Kind, source, pixel scale, FWHM (header and re-measured), sum and centring per PSF."""
    rows = []
    for path in paths:
        data = image_data(path)
        header = fits.getheader(path)
        scale = float(header.get("PIXSCALE", np.nan))
        peak = np.unravel_index(int(np.argmax(data)), data.shape)
        centre = ((data.shape[0] - 1) // 2, (data.shape[1] - 1) // 2)
        rows.append(
            {
                "file": Path(path).name,
                "band": header.get("BAND", ""),
                "kind": header.get("PSFKIND", ""),
                "source": header.get("PSFSRC", ""),
                "pixel_scale": scale,
                "shape": "x".join(map(str, data.shape)),
                "fwhm_arcsec": measure_fwhm(data, scale),
                "fwhm_reported": header.get("FWHMSRC", np.nan),
                "sum": float(data.sum()),
                "peak_centred": peak == centre,
            }
        )
    return pd.DataFrame(rows)


def radial_profile(
    data: np.ndarray, scale: float, nbins: int = 40
) -> tuple[np.ndarray, np.ndarray]:
    """Azimuthally averaged profile (radius in arcsec, value normalised to the peak)."""
    cy, cx = np.unravel_index(int(np.argmax(data)), data.shape)
    yy, xx = np.indices(data.shape)
    r = np.hypot(xx - cx, yy - cy) * scale
    rmax = min(data.shape) / 2 * scale
    edges = np.linspace(0, rmax, nbins + 1)
    idx = np.digitize(r.ravel(), edges) - 1
    prof = np.array(
        [data.ravel()[idx == i].mean() if np.any(idx == i) else np.nan for i in range(nbins)]
    )
    return 0.5 * (edges[1:] + edges[:-1]), prof / np.nanmax(prof)


def ellipticity(data: np.ndarray) -> float:
    """1 - b/a from the second moments of the positive pixels."""
    d = np.clip(data, 0, None)
    yy, xx = np.indices(d.shape)
    w = d.sum()
    x0, y0 = (xx * d).sum() / w, (yy * d).sum() / w
    qxx = ((xx - x0) ** 2 * d).sum() / w
    qyy = ((yy - y0) ** 2 * d).sum() / w
    qxy = ((xx - x0) * (yy - y0) * d).sum() / w
    tr, det = qxx + qyy, qxx * qyy - qxy**2
    l1 = tr / 2 + np.sqrt(max(tr**2 / 4 - det, 0))
    l2 = tr / 2 - np.sqrt(max(tr**2 / 4 - det, 0))
    return float(1 - np.sqrt(max(l2, 0) / l1)) if l1 > 0 else np.nan


# --- sky -----------------------------------------------------------------------------------


def sky_squares(
    ax: plt.Axes,
    ra: Sequence[float],
    dec: Sequence[float],
    size_arcsec: Sequence[float] | float,
    **kw: Any,
) -> None:
    """Draw cutout footprints (squares, tangent-plane approximation) on an RA/Dec axis."""
    sizes = np.broadcast_to(np.asarray(size_arcsec, float), np.shape(ra))
    for r, d, s in zip(ra, dec, sizes, strict=True):
        h = s / 3600 / 2
        dr = h / np.cos(np.radians(d))
        ax.add_patch(plt.Rectangle((r - dr, d - h), 2 * dr, 2 * h, fill=False, **kw))
    ax.set_xlabel("RA (deg)")
    ax.set_ylabel("Dec (deg)")
    ax.invert_xaxis()


def pixel_offsets(path: str | Path, coords: SkyCoord) -> np.ndarray:
    """Pixel positions of ``coords`` in an image."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wcs = WCS(fits.getheader(path)).celestial
    return np.array(wcs.world_to_pixel(coords))
