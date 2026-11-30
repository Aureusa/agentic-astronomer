"""Quick-look PNGs of FITS cutouts, for people to inspect (and agents, on request).

- ``render_png``: one image, stretched (asinh by default), north up.
- ``render_mosaic``: a labelled grid of many cutouts; paged at ``MAX_TILES`` per PNG.

Uses Pillow only. Images are not meant for measurement: the stretch is chosen for
seeing structure (percentile clipping, then asinh / linear / log / sqrt).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits

from agentic_astronomer.core.errors import InvalidQueryError

STRETCHES = ("asinh", "linear", "log", "sqrt")
MAX_TILES = 100
LABEL_HEIGHT = 14


def load_image(path: str | Path) -> np.ndarray[Any, Any]:
    """2-D float image from a FITS file: the first image HDU; a TESS target pixel file or a
    cube gives its median over the first axis."""
    with fits.open(path, memmap=False) as hdul:
        for hdu in hdul:
            if (
                isinstance(hdu, fits.BinTableHDU)
                and hdu.columns is not None
                and ("FLUX" in hdu.columns.names)
            ):
                cube = np.asarray(hdu.data["FLUX"], dtype=float)
                with np.errstate(all="ignore"):
                    return np.asarray(np.nanmedian(cube, axis=0))
            if hdu.is_image and hdu.data is not None and np.asarray(hdu.data).ndim >= 2:
                data = np.asarray(hdu.data, dtype=float)
                while data.ndim > 2:
                    with np.errstate(all="ignore"):
                        data = np.nanmedian(data, axis=0)
                return data
    raise InvalidQueryError(f"{path} has no image data to show.")


def stretch(
    data: np.ndarray[Any, Any],
    method: str = "asinh",
    percentiles: tuple[float, float] = (0.5, 99.5),
) -> np.ndarray[Any, Any]:
    """Map an image to uint8 for display. NaNs become black."""
    if method not in STRETCHES:
        raise InvalidQueryError(f"Unknown stretch {method!r}; use one of {', '.join(STRETCHES)}.")
    finite = np.isfinite(data)
    out = np.zeros(data.shape, dtype=np.uint8)
    if not finite.any():
        return out
    lo, hi = np.percentile(data[finite], percentiles)
    if hi <= lo:
        hi = lo + 1.0
    x = np.clip((np.where(finite, data, lo) - lo) / (hi - lo), 0.0, 1.0)
    if method == "asinh":
        a = 10.0
        x = np.arcsinh(a * x) / np.arcsinh(a)
    elif method == "log":
        a = 1000.0
        x = np.log1p(a * x) / np.log1p(a)
    elif method == "sqrt":
        x = np.sqrt(x)
    out[finite] = np.round(x[finite] * 255).astype(np.uint8)
    return out


def _to_pil(data: np.ndarray[Any, Any], method: str) -> Any:
    from PIL import Image

    # FITS rows start at the bottom; flip so north is up (for standard orientation).
    return Image.fromarray(np.flipud(stretch(data, method)), mode="L")


def render_png(
    path: str | Path,
    out: str | Path | None = None,
    *,
    method: str = "asinh",
    min_size: int = 256,
) -> Path:
    """Render one FITS image to PNG (upscaled to at least ``min_size`` px for viewing)."""
    from PIL import Image

    path = Path(path)
    out = Path(out) if out else path.with_suffix(".png")
    image = _to_pil(load_image(path), method)
    scale = max(1, math.ceil(min_size / max(image.size)))
    if scale > 1:
        image = image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return out


def render_mosaic(
    paths: Sequence[str | Path],
    out: str | Path,
    *,
    method: str = "asinh",
    tile_px: int = 128,
    ncols: int | None = None,
    labels: Sequence[str] | None = None,
    sample: int | None = None,
    seed: int = 0,
) -> dict[str, Any]:
    """Grid of cutouts with labels. More than ``MAX_TILES`` images go to several pages
    (``out`` gets ``_p2``, ``_p3``, ... suffixes). Unreadable files become a grey tile.
    ``sample`` picks a random subset (reproducible with ``seed``)."""
    from PIL import Image, ImageDraw

    items = list(
        zip([Path(p) for p in paths], labels or [Path(p).stem for p in paths], strict=True)
    )
    if not items:
        raise InvalidQueryError("No images given.")
    if sample is not None and sample < len(items):
        items = random.Random(seed).sample(items, sample)
    tile_px = max(32, min(int(tile_px), 512))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pages: list[str] = []
    problems: list[str] = []
    for page_no, start in enumerate(range(0, len(items), MAX_TILES), start=1):
        chunk = items[start : start + MAX_TILES]
        cols = ncols or min(10, math.ceil(math.sqrt(len(chunk))))
        rows = math.ceil(len(chunk) / cols)
        canvas = Image.new("L", (cols * tile_px, rows * (tile_px + LABEL_HEIGHT)), color=0)
        draw = ImageDraw.Draw(canvas)
        for k, (path, label) in enumerate(chunk):
            x, y = (k % cols) * tile_px, (k // cols) * (tile_px + LABEL_HEIGHT)
            try:
                tile = _to_pil(load_image(path), method).resize(
                    (tile_px, tile_px), Image.Resampling.LANCZOS
                )
            except Exception as exc:
                tile = Image.new("L", (tile_px, tile_px), color=96)
                problems.append(f"{path.name}: {type(exc).__name__}")
            canvas.paste(tile, (x, y + LABEL_HEIGHT))
            draw.text((x + 2, y + 1), str(label)[: tile_px // 6], fill=255)
        page_path = out if page_no == 1 else out.with_name(f"{out.stem}_p{page_no}{out.suffix}")
        canvas.save(page_path)
        pages.append(str(page_path))
    result: dict[str, Any] = {
        "pages": pages,
        "n_images": len(items),
        "stretch": method,
        "tile_px": tile_px,
    }
    if problems:
        result["unreadable"] = problems[:10]
    return result
