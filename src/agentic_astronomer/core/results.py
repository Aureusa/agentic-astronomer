"""Result types returned by archive operations.

Data always lives on disk. A result holds the path plus a few facts about the data,
and ``summary()`` turns those into a short, JSON-serialisable dict for the model.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits
from astropy.table import Table
from astropy.utils.exceptions import AstropyWarning
from astropy.wcs import WCS
from astropy.wcs.utils import proj_plane_pixel_scales

from agentic_astronomer.core.limits import DEFAULT_MAX_ROWS, MAX_COLUMNS_IN_SUMMARY


def _round(value: float | None, digits: int = 6) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


@dataclass(frozen=True)
class TableResult:
    """A table saved to disk."""

    path: Path
    n_rows: int
    columns: list[str]
    truncated: bool = False
    max_rows: int | None = None
    archive: str | None = None
    provenance_path: Path | None = None
    notes: tuple[str, ...] = ()
    """Things the reader should know, e.g. 'served by a mirror' or 'partial coverage'."""

    def summary(self) -> dict[str, Any]:
        shown = self.columns[:MAX_COLUMNS_IN_SUMMARY]
        hidden = len(self.columns) - len(shown)
        out: dict[str, Any] = {
            "path": str(self.path),
            "n_rows": self.n_rows,
            "n_columns": len(self.columns),
            "columns": shown + ([f"... (+{hidden} more)"] if hidden else []),
            "truncated": self.truncated,
        }
        if self.truncated:
            out["note"] = (
                f"Output truncated to {self.n_rows} rows (max_rows={self.max_rows}). "
                "Narrow the query or raise max_rows to get more."
            )
        if self.archive:
            out["archive"] = self.archive
        if self.provenance_path:
            out["provenance"] = str(self.provenance_path)
        if self.notes:
            out["notes"] = list(self.notes)
        return out

    @classmethod
    def from_table(
        cls,
        table: Table,
        path: str | Path,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        truncated: bool | None = None,
        archive: str | None = None,
        overwrite: bool = True,
    ) -> TableResult:
        """Write ``table`` to ``path`` (format from the extension), capped at ``max_rows``.

        ``truncated`` can be passed explicitly when the archive itself applied the limit
        (e.g. a query run with ``TOP max_rows + 1``); otherwise it is inferred from the
        table length.
        """
        if max_rows < 1:
            raise ValueError(f"max_rows must be >= 1, got {max_rows}")
        path = Path(path)
        was_truncated = len(table) > max_rows
        if was_truncated:
            table = table[:max_rows]
        path.parent.mkdir(parents=True, exist_ok=True)
        table.write(path, overwrite=overwrite)
        return cls(
            path=path,
            n_rows=len(table),
            columns=list(table.colnames),
            truncated=was_truncated if truncated is None else truncated,
            max_rows=max_rows,
            archive=archive,
        )


STATS_MAX_PIXELS = 4_000_000


def image_stats(data: np.ndarray[Any, Any]) -> dict[str, float | None]:
    """Robust summary statistics of an image, ignoring NaNs and infinities."""
    if getattr(data, "ndim", 0) == 2 and data.size > STATS_MAX_PIXELS:
        # Large images: statistics from a regular subsample keep memory bounded.
        step = math.ceil(math.sqrt(data.size / STATS_MAX_PIXELS))
        data = data[::step, ::step]
    arr = np.asarray(data, dtype=np.float32)
    finite = arr[np.isfinite(arr)]
    nan_fraction = 1.0 - finite.size / arr.size if arr.size else 1.0
    if finite.size == 0:
        return {
            "min": None,
            "max": None,
            "median": None,
            "std": None,
            "nan_fraction": _round(nan_fraction, 4),
        }
    return {
        "min": _round(finite.min()),
        "max": _round(finite.max()),
        "median": _round(float(np.median(finite))),
        "std": _round(finite.std()),
        "nan_fraction": _round(nan_fraction, 4),
    }


@dataclass(frozen=True)
class ImageResult:
    """An image (usually a FITS cutout) saved to disk."""

    path: Path
    shape: tuple[int, ...]
    band: str | None = None
    wcs_center: tuple[float, float] | None = None
    """(RA, Dec) of the image centre in degrees, ICRS."""
    pixel_scale_arcsec: float | None = None
    stats: dict[str, float | None] = field(default_factory=dict)
    archive: str | None = None
    provenance_path: Path | None = None
    notes: tuple[str, ...] = ()

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "path": str(self.path),
            "shape": list(self.shape),
            "band": self.band,
            "wcs_center_deg": list(self.wcs_center) if self.wcs_center else None,
            "pixel_scale_arcsec": self.pixel_scale_arcsec,
            "stats": self.stats,
        }
        if self.shape and len(self.shape) >= 2 and self.pixel_scale_arcsec:
            ny, nx = self.shape[-2:]
            out["size_arcsec"] = [
                _round(nx * self.pixel_scale_arcsec, 2),
                _round(ny * self.pixel_scale_arcsec, 2),
            ]
        if self.archive:
            out["archive"] = self.archive
        if self.provenance_path:
            out["provenance"] = str(self.provenance_path)
        if self.notes:
            out["notes"] = list(self.notes)
        return out

    @classmethod
    def from_fits(
        cls,
        path: str | Path,
        *,
        band: str | None = None,
        hdu: int | str | None = None,
        archive: str | None = None,
    ) -> ImageResult:
        """Build a result by reading a FITS file: shape, WCS centre, pixel scale, stats.

        With ``hdu=None`` the first HDU that contains image data is used.
        """
        path = Path(path)
        # Memory-mapped: large cutouts are never loaded whole (stats use a subsample).
        with fits.open(path, memmap=True) as hdul:
            if hdu is None:
                candidates = [h for h in hdul if h.is_image and h.data is not None]
                if not candidates:
                    raise ValueError(f"{path} contains no image data")
                image_hdu = candidates[0]
            else:
                image_hdu = hdul[hdu]
            data = image_hdu.data
            shape = tuple(int(n) for n in data.shape)
            header = image_hdu.header.copy()
            stats = image_stats(data)

        center, scale = _wcs_center_and_scale(header, shape)
        return cls(
            path=path,
            shape=shape,
            band=band,
            wcs_center=center,
            pixel_scale_arcsec=scale,
            stats=stats,
            archive=archive,
        )


def _wcs_center_and_scale(
    header: fits.Header, shape: tuple[int, ...]
) -> tuple[tuple[float, float] | None, float | None]:
    """Celestial centre (deg, ICRS) and mean pixel scale (arcsec) from a header."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", AstropyWarning)
        try:
            wcs = WCS(header).celestial
        except Exception:
            return None, None
    if not wcs.has_celestial or wcs.naxis != 2 or len(shape) < 2:
        return None, None
    ny, nx = shape[-2:]
    try:
        sky = wcs.pixel_to_world((nx - 1) / 2, (ny - 1) / 2).icrs
        center = (_round(sky.ra.deg), _round(sky.dec.deg))
        scales_deg = proj_plane_pixel_scales(wcs)
        scale = _round(float(np.mean(scales_deg)) * 3600.0, 6)
    except Exception:
        return None, None
    if center[0] is None or center[1] is None:
        return None, scale
    return (center[0], center[1]), scale


@dataclass(frozen=True)
class DownloadResult:
    """One or more downloaded product files."""

    files: tuple[Path, ...]
    total_mb: float
    product_id: str
    archive: str | None = None
    provenance_path: Path | None = None
    notes: tuple[str, ...] = ()

    @property
    def path(self) -> Path:
        """The first (often only) file."""
        return self.files[0]

    def summary(self) -> dict[str, Any]:
        shown = [str(f) for f in self.files[:20]]
        out: dict[str, Any] = {
            "product_id": self.product_id,
            "n_files": len(self.files),
            "files": shown
            + ([f"... (+{len(self.files) - 20} more)"] if len(self.files) > 20 else []),
            "total_mb": round(self.total_mb, 3),
        }
        if self.archive:
            out["archive"] = self.archive
        if self.provenance_path:
            out["provenance"] = str(self.provenance_path)
        if self.notes:
            out["notes"] = list(self.notes)
        return out
