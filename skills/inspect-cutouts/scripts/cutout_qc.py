"""Mechanical quality checks for a folder of cutouts; writes qc.csv and suggests flags.

    python cutout_qc.py <folder> [--out <folder>/qc.csv]
    python cutout_qc.py <folder> --blank [--max-source-fraction 0.05] [--max-peak-snr 100]

Per cutout: shape, NaN fraction, fraction of pixels exactly 0 (Euclid MER mosaics set
saturated cores to 0), peak signal-to-noise, offset of the image centre from the requested
position (from the provenance sidecar), and whether the pixels duplicate another cutout.
Suggested flags:

  missing_data   > 1 % NaN pixels (edge of the footprint, gaps)
  saturated      > 0.1 % pixels exactly 0 inside the image (saturated star core)
  truncated      more than 2 px smaller than the batch's typical shape (cut at an image
                 edge); the cutout service's 1 px rounding differences are ignored
  wrong_position image centre > 1" (or 1.5 px) from the requested position
  duplicate      pixel-identical to another cutout
  stack          Euclid cutout from a single-observation stack, not a MER mosaic
                 (patchy background; NISP stacks keep the native 0.3"/px)
  no_source      peak < 5 sigma above the background (nothing detected)

With --blank (blank-sky cutouts, e.g. backgrounds for injecting simulated objects), an
empty cutout is the goal, so no_source is not flagged; instead:

  not_blank      the largest source (connected pixels > 3 sigma after 3x3 smoothing)
                 covers more than --max-source-fraction of the cutout, or the peak is
                 above --max-peak-snr sigma (a bright star or compact galaxy). Faint
                 small galaxies pass.

largest_source_fraction and source_fraction (all sources together) are written for every
cutout, so thresholds can be tuned from qc.csv without re-running.

Things only the eye sees (satellite trails, ghosts, blends, diffraction spikes reaching
in from outside, odd backgrounds) need a look at the mosaic: see SKILL.md.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import warnings
from collections import Counter
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS
from scipy import ndimage

MIN_REGION_PX = 5  # smaller connected regions above 3 sigma are noise


def source_fractions(data: np.ndarray) -> tuple[float, float]:
    """(largest connected source, all sources) as fractions of the cutout's pixels.

    Sources = pixels more than 3 sigma above the median after a 3x3 box smoothing (sigma
    from the MAD of the smoothed image, so correlated noise is accounted for), in
    connected regions of at least MIN_REGION_PX pixels. NaNs count as background.
    """
    finite = np.isfinite(data)
    if not finite.any():
        return 0.0, 0.0
    filled = np.where(finite, data, np.nanmedian(data)).astype(np.float32)
    smooth = ndimage.uniform_filter(filled, size=3)
    values = smooth[finite]
    median = float(np.median(values))
    sigma = float(np.median(np.abs(values - median))) * 1.4826 or 1e-12
    labels, n = ndimage.label((smooth > median + 3 * sigma) & finite)
    if n == 0:
        return 0.0, 0.0
    sizes = np.bincount(labels.ravel())[1:]
    sizes = sizes[sizes >= MIN_REGION_PX]
    total = data.size
    if not sizes.size:
        return 0.0, 0.0
    return round(float(sizes.max()) / total, 4), round(float(sizes.sum()) / total, 4)


def is_truncated(shape: str, typical: str, tolerance_px: int = 2) -> bool:
    """True if any dimension is more than tolerance_px smaller than the typical shape."""
    dims, ref = shape.split("x"), typical.split("x")
    if len(dims) != len(ref):
        return True
    return any(int(d) < int(t) - tolerance_px for d, t in zip(dims, ref, strict=True))


def measure(path: Path) -> dict[str, object]:
    with fits.open(path, memmap=True) as hdul:
        hdu = next(h for h in hdul if h.is_image and h.data is not None)
        data = np.asarray(hdu.data, dtype=np.float32)
        header = hdu.header
    finite = np.isfinite(data)
    values = data[finite]
    row: dict[str, object] = {
        "file": path.name,
        "id": path.stem,
        "shape": "x".join(str(n) for n in data.shape),
        "nan_fraction": round(1 - finite.mean(), 4),
        "zero_fraction": round(float(np.mean(values == 0)) if values.size else 0.0, 4),
        "hash": hashlib.md5(data.tobytes()).hexdigest(),
    }
    if values.size:
        median = float(np.median(values))
        mad = float(np.median(np.abs(values - median))) * 1.4826 or 1e-12
        row["peak_snr"] = round((float(values.max()) - median) / mad, 1)
    else:
        row["peak_snr"] = 0.0
    image = data if data.ndim == 2 else data[(0,) * (data.ndim - 2)]
    row["largest_source_fraction"], row["source_fraction"] = source_fractions(image)
    row["offset_arcsec"] = ""
    row["image_kind"] = ""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wcs = WCS(header).celestial
    row["pixel_scale_arcsec"] = (
        round(float(u.Quantity(wcs.proj_plane_pixel_scales()).mean().to_value(u.arcsec)), 4)
        if wcs.has_celestial
        else ""
    )
    side = path.with_name(path.name + ".provenance.json")
    if side.exists():
        query = json.loads(side.read_text()).get("query", {})
        if isinstance(query, dict):
            row["image_kind"] = query.get("image_kind", "")
        if isinstance(query, dict) and "ra_deg" in query and wcs.has_celestial:
            ny, nx = data.shape[-2:]
            centre = wcs.pixel_to_world((nx - 1) / 2, (ny - 1) / 2)
            requested = SkyCoord(query["ra_deg"] * u.deg, query["dec_deg"] * u.deg)
            row["offset_arcsec"] = round(float(centre.separation(requested).arcsec), 2)
    return row


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("folder")
    parser.add_argument("--out")
    parser.add_argument(
        "--blank", action="store_true", help="blank-sky cutouts: flag not_blank, not no_source"
    )
    parser.add_argument("--max-source-fraction", type=float, default=0.05)
    parser.add_argument("--max-peak-snr", type=float, default=100.0)
    args = parser.parse_args()
    folder = Path(args.folder)
    files = sorted(p for p in folder.glob("*.fits"))
    if not files:
        print(f"No FITS files in {folder}")
        return 1
    rows = [measure(p) for p in files]
    typical = Counter(r["shape"] for r in rows).most_common(1)[0][0]
    hashes = Counter(r["hash"] for r in rows)
    for r in rows:
        flags = []
        if float(r["nan_fraction"]) > 0.01:
            flags.append("missing_data")
        if float(r["zero_fraction"]) > 0.001:
            flags.append("saturated")
        if is_truncated(str(r["shape"]), str(typical)):
            flags.append("truncated")
        if r["offset_arcsec"] != "" and float(r["offset_arcsec"]) > 1.0:
            flags.append("wrong_position")
        if hashes[r["hash"]] > 1:
            flags.append("duplicate")
        if r["image_kind"] == "observation stack":
            flags.append("stack")
        if args.blank:
            if (
                float(r["largest_source_fraction"]) > args.max_source_fraction
                or float(r["peak_snr"]) > args.max_peak_snr
            ):
                flags.append("not_blank")
        elif float(r["peak_snr"]) < 5:
            flags.append("no_source")
        r["suggested_flags"] = ";".join(flags)
    out = Path(args.out) if args.out else folder / "qc.csv"
    fields = [
        "id",
        "file",
        "shape",
        "pixel_scale_arcsec",
        "image_kind",
        "nan_fraction",
        "zero_fraction",
        "peak_snr",
        "offset_arcsec",
        "largest_source_fraction",
        "source_fraction",
        "suggested_flags",
    ]
    with open(out, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(f for r in rows for f in str(r["suggested_flags"]).split(";") if f)
    flagged = sum(bool(r["suggested_flags"]) for r in rows)
    print(
        f"{len(rows)} cutouts (typical shape {typical}); {flagged} with suggested flags: "
        + (", ".join(f"{k} {v}" for k, v in counts.most_common()) or "none")
    )
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
